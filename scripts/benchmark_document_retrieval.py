"""Offline paired PT/EN retrieval benchmark. Never imports the app or opens an index.

Run with a Python containing numpy, onnxruntime, psutil and tokenizers:
  python -B scripts/benchmark_document_retrieval.py --self-test
  python -B scripts/benchmark_document_retrieval.py --check-minilm --output result.json
  python -B scripts/benchmark_document_retrieval.py --verify result.json

--check-minilm additionally requires the cached native snapshot, torch and
sentence-transformers. All timings/peak RSS are captured BEFORE that check.
No Internet, uploads, model exports, vector DB, live app or disk-cache flush.
"""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from heapq import nsmallest
import json
import math
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess
import sys
from time import perf_counter_ns
import unicodedata


HERE = Path(__file__).resolve()
FIXTURE = HERE.parent / "fixtures" / "document_retrieval" / "pt_en_v1.json"
KINDS = ("pt_paraphrase", "en_paraphrase", "exact_code", "numeric", "near_miss", "pt_to_en", "en_to_pt")
METHODS = ("lexical", "minilm_dense", "minilm_hybrid", "e5_dense", "e5_hybrid")
DEPTH, RRF_C, LEX_WEIGHT = 3, 12, 0.5
K1, B = 1.2, 0.75
MAX_DOCS, DOC_TOKENS, QUERY_TOKENS = 4096, 512, 64
TOKEN = re.compile(r"[^\W_]+(?:(?:[-_./:]|,(?=\d))[^\W_]+)*")


@dataclass(frozen=True)
class Model:
    repo: str
    revision: str
    graph: str
    graph_sha256: str
    limit: int
    pad: str
    query_prefix: str
    passage_prefix: str


MODELS = {
    "minilm": Model("sentence-transformers/all-MiniLM-L6-v2", "1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
                    "onnx/model_O2.onnx", "1de3905029190b398c7d300b530e320cf4b5e7d3dfb9af1429ebd73fd9a16faf",
                    256, "[PAD]", "", ""),
    "e5": Model("intfloat/multilingual-e5-small", "614241f622f53c4eeff9890bdc4f31cfecc418b3",
                "onnx/model_qint8_avx512_vnni.onnx", "dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88",
                512, "<pad>", "query: ", "passage: "),
}


def fixture():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    docs = sorted(data["documents"], key=lambda d: d["id"])
    queries = data["queries"]
    by_id = {d["id"]: d for d in docs}
    if len(by_id) != len(docs) or len({q["id"] for q in queries}) != len(queries):
        raise ValueError("Duplicate document or query ID")
    for row in [*docs, *queries]:
        if row["lang"] not in {"pt", "en"} or not row["text"].strip():
            raise ValueError(row["id"])
    for q in queries:
        kind, gold, foil = q["kind"], q["gold"], q.get("foil")
        direction = f"{q['lang']}_to_{by_id[gold]['lang']}"
        if (kind not in KINDS or ("_to_" in kind and kind != direction)
                or ("_to_" not in kind and q["lang"] != by_id[gold]["lang"])
                or (kind.endswith("paraphrase") and not kind.startswith(q["lang"]))
                or (kind in {"numeric", "exact_code", "near_miss"} and foil not in by_id)
                or foil == gold):
            raise ValueError(f"Inconsistent judgment: {q['id']}")
    return docs, queries


def terms(text):
    folded = unicodedata.normalize("NFKD", text.casefold())
    return TOKEN.findall("".join(c for c in folded if not unicodedata.combining(c)))


class BM25:
    """Bounded Okapi postings index; positive IDF, no stoplist or fuzzy expansion."""
    def __init__(self, texts):
        if not 0 < len(texts) <= MAX_DOCS:
            raise ValueError("Corpus outside benchmark BM25 bound")
        self.postings = defaultdict(list)
        lengths = []
        for i, text in enumerate(texts):
            tokens = terms(text)[:DOC_TOKENS]
            lengths.append(len(tokens))
            for term, count in Counter(tokens).items():
                self.postings[term].append((i, count))
        avg = statistics.mean(lengths) or 1
        self.norm = [K1 * (1 - B + B * n / avg) for n in lengths]
        self.idf = {t: math.log1p((len(texts) - len(p) + 0.5) / (len(p) + 0.5))
                    for t, p in self.postings.items()}

    def rank(self, text):
        scores = defaultdict(float)
        for t in dict.fromkeys(terms(text)[:QUERY_TOKENS]):
            for i, tf in self.postings.get(t, ()):
                scores[i] += self.idf[t] * tf * (K1 + 1) / (tf + self.norm[i])
        return nsmallest(DEPTH, scores, key=lambda i: (-scores[i], i))


def fuse(dense, lexical):
    scores = defaultdict(float)
    for ranking, weight in ((dense, 1 - LEX_WEIGHT), (lexical, LEX_WEIGHT)):
        for rank, i in enumerate(ranking, 1):
            scores[i] += weight / (RRF_C + rank)
    dense_order = {i: j for j, i in enumerate(dense)}
    return nsmallest(DEPTH, scores, key=lambda i: (-scores[i], dense_order.get(i, DEPTH), i))


def ms(start, end=None):
    return ((perf_counter_ns() if end is None else end) - start) / 1e6


def latency(samples):
    ordered = sorted(samples)
    return {"n": len(samples), "p50_ms": round(statistics.median(ordered), 3),
            "p95_ms": round(ordered[math.ceil(.95 * len(ordered)) - 1], 3)}


def file_digest(path):
    digest = sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def text_digest(path):
    # A Windows checkout with CRLF and a Linux checkout with LF are the same input.
    return sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def limits(threads):
    for var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
                "BLIS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[var] = str(threads)
    os.environ.update(TOKENIZERS_PARALLELISM="false", RAYON_NUM_THREADS="1", CUDA_VISIBLE_DEVICES="",
                      HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", TRANSFORMERS_OFFLINE="1",
                      PYTHONDONTWRITEBYTECODE="1", OMP_WAIT_POLICY="PASSIVE")


def has_vnni():
    try:
        from numpy._core._multiarray_umath import __cpu_features__ as flags
    except ImportError:
        try:
            from numpy.core._multiarray_umath import __cpu_features__ as flags
        except ImportError:
            return False
    return bool(flags.get("AVX512F") and flags.get("AVX512VNNI"))


def cpu_name():
    if os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            return winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    return platform.processor() or platform.machine()


def peak_mib(process):
    if os.name == "nt":
        return round(process.memory_info().peak_wset / 2**20, 1)
    import resource
    scale = 1 if sys.platform == "darwin" else 1024
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale / 2**20, 1)


def pool(hidden, mask):
    import numpy as np
    weights = mask.astype(np.float32)
    means = np.einsum("bsh,bs->bh", hidden, weights) / weights.sum(axis=1, keepdims=True).clip(min=1)
    norms = np.linalg.norm(means, axis=1, keepdims=True)
    if not np.all(np.isfinite(norms) & (norms > 0)):
        raise ValueError("Non-finite or empty embedding")
    return means / norms


class Encoder:
    def __init__(self, root, model, threads):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        if model is MODELS["e5"] and not has_vnni():
            raise RuntimeError("E5 skipped: this process cannot confirm AVX512F and AVX512VNNI; no fallback")
        options = ort.SessionOptions()
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.intra_op_num_threads, options.inter_op_num_threads = threads, 1
        options.enable_cpu_mem_arena = False
        for pool_name in ("intra_op", "inter_op"):
            options.add_session_config_entry(f"session.{pool_name}.allow_spinning", "0")
        ort.disable_telemetry_events()
        self.session = ort.InferenceSession(str(root / model.graph), sess_options=options,
                                            providers=["CPUExecutionProvider"])
        if self.session.get_providers() != ["CPUExecutionProvider"]:
            raise RuntimeError("Unexpected execution provider")
        self.inputs = [x.name for x in self.session.get_inputs()]
        self.output = next(x.name for x in self.session.get_outputs() if x.name == "last_hidden_state")
        self.model = model
        self.tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=model.limit)
        pad_id = self.tokenizer.token_to_id(model.pad)
        if pad_id is None:
            raise ValueError("Snapshot does not contain expected pad token")
        self.tokenizer.enable_padding(pad_id=pad_id, pad_token=model.pad)

    def encode(self, texts, *, query=False):
        import numpy as np
        prefix = self.model.query_prefix if query else self.model.passage_prefix
        rows = self.tokenizer.encode_batch([prefix + t for t in texts])
        fields = {"input_ids": "ids", "attention_mask": "attention_mask", "token_type_ids": "type_ids"}
        feed = {name: np.asarray([getattr(r, fields[name]) for r in rows], dtype=np.int64)
                for name in self.inputs}
        hidden, = self.session.run([self.output], feed)
        vectors = pool(hidden, feed["attention_mask"])
        if vectors.shape != (len(texts), 384) or vectors.dtype != np.float32:
            raise ValueError(f"Unexpected embedding output {vectors.shape}, {vectors.dtype}")
        return vectors


def timing_chunks(docs):
    """32 balanced, roughly 900-character chunks; throughput only, never indexed."""
    by_lang = {lang: [d["text"] for d in docs if d["lang"] == lang] for lang in ("pt", "en")}
    result = []
    for i in range(32):
        source = by_lang[("pt", "en")[i % 2]]
        pos, chunk = i // 2, ""
        while len(chunk) < 900:
            chunk = (chunk + " " + source[pos % len(source)]).strip()
            pos += 1
        result.append(chunk[:900].rsplit(" ", 1)[0])
    return result


def time_batches(encoder, chunks, repeats):
    timings = {}
    for size in (8, 32):
        encoder.encode(chunks[:size])  # Prime each shape; excluded from samples.
        batches, passes = [], []
        for _ in range(repeats):
            start = perf_counter_ns()
            for i in range(0, len(chunks), size):
                t = perf_counter_ns()
                encoder.encode(chunks[i:i + size])
                batches.append(ms(t))
            passes.append(ms(start))
        timings[f"b{size}"] = {**latency(batches),
                                "pass_ms": [round(p, 2) for p in passes],
                                "docs_s": round(len(chunks) * 1000 / statistics.median(passes), 2)}
    return timings


def native_check(encoder, root, threads):
    import numpy as np
    import torch
    import sentence_transformers as st
    torch.set_num_threads(threads)
    torch.set_num_interop_threads(1)
    probes = ["Devolucao na caixa lateral.", "Return the folded bicycle after 07:04.",
              "CX_07-R", "texto e medidas 4,5 litros " * 100]
    onnx = encoder.encode(probes)
    native = st.SentenceTransformer(str(root), device="cpu", local_files_only=True)
    native.float()
    expected = native.encode(probes, batch_size=len(probes), show_progress_bar=False,
                             convert_to_numpy=True)
    np.testing.assert_allclose(onnx, expected, rtol=1e-4, atol=1e-5)
    return {"probes": len(probes), "torch": torch.__version__, "sentence_transformers": st.__version__,
            "max_abs_difference": float(np.max(np.abs(onnx - expected))), "rtol": 1e-4, "atol": 1e-5}


def worker(args):
    start = perf_counter_ns()
    import numpy as np
    import onnxruntime as ort
    import psutil
    import tokenizers
    process = psutil.Process()
    if os.name == "nt":
        process.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    elif hasattr(os, "nice"):
        os.nice(5)
    docs, queries = fixture()
    texts = [d["text"] for d in docs]
    model = MODELS[args.worker]
    root = args.hub / ("models--" + model.repo.replace("/", "--")) / "snapshots" / model.revision
    before = perf_counter_ns()
    encoder = Encoder(root, model, args.threads)
    ready = perf_counter_ns()
    rss_loaded = round(process.memory_info().rss / 2**20, 1)
    t = perf_counter_ns()
    first = encoder.encode([queries[0]["text"]], query=True)[0]
    first_done = perf_counter_ns()
    vectors = np.concatenate([encoder.encode(texts[i:i + 32]) for i in range(0, len(texts), 32)])
    indexed = perf_counter_ns()
    bm25 = BM25(texts)
    lexical_ready = perf_counter_ns()

    def dense_rank(vector):
        scores = vectors @ vector
        return nsmallest(DEPTH, range(len(scores)), key=lambda i: (-float(scores[i]), i))

    fuse(dense_rank(first), bm25.rank(queries[0]["text"]))
    cold = {"worker_setup_ms": ms(start, before), "model_load_ms": ms(before, ready),
            "first_query_encode_ms": ms(t, first_done), "spawn_to_first_vector_ms": ms(args.spawn, first_done),
            "corpus_encode_b32_ms": ms(first_done, indexed), "bm25_build_ms": ms(indexed, lexical_ready),
            "spawn_to_first_indexed_hybrid_ms": ms(args.spawn)}
    np.testing.assert_allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-5)
    rankings, samples = {}, defaultdict(list)
    for q in queries:
        t = perf_counter_ns()
        vector = encoder.encode([q["text"]], query=True)[0]
        encoded = perf_counter_ns()
        dense = dense_rank(vector)
        dense_done = perf_counter_ns()
        lexical = bm25.rank(q["text"])
        hybrid = fuse(dense, lexical)
        done = perf_counter_ns()
        for name, elapsed in (("query_encode", ms(t, encoded)), ("dense", ms(t, dense_done)),
                              ("hybrid", ms(t, done)), ("bm25_and_fusion", ms(dense_done, done))):
            samples[name].append(elapsed)
        rankings[q["id"]] = [[docs[i]["id"] for i in rank] for rank in (lexical, dense, hybrid)]
    chunks = timing_chunks(docs)
    batch = time_batches(encoder, chunks, args.repeats)
    peak = peak_mib(process)
    # Hashing, optional native parity and token counts are outside all resource measurements.
    check = native_check(encoder, root, args.threads) if args.check_minilm and args.worker == "minilm" else None
    encoder.tokenizer.no_truncation()
    encoder.tokenizer.no_padding()
    def length_stats(values, prefix):
        lengths = [len(encoder.tokenizer.encode(prefix + v).ids) for v in values]
        return {"min": min(lengths), "median": statistics.median(lengths), "max": max(lengths),
                "truncated": sum(n > model.limit for n in lengths)}
    graph_hash = file_digest(root / model.graph)
    if graph_hash != model.graph_sha256:
        raise ValueError(f"Graph does not match pinned snapshot: {model.repo}")
    return {"model": {"repo": model.repo, "revision": model.revision, "graph": model.graph,
                      "graph_sha256": graph_hash, "graph_bytes": (root / model.graph).stat().st_size,
                      "tokenizer": "tokenizer.json", "tokenizer_sha256": file_digest(root / "tokenizer.json"),
                      "limit": model.limit, "prefixes_query_passage": [model.query_prefix, model.passage_prefix],
                      "inputs": encoder.inputs, "output": encoder.output},
            "environment": {"cpu": cpu_name(), "avx512vnni": has_vnni(), "os": platform.system(),
                            "os_release": platform.release(), "arch": platform.machine(),
                            "python": platform.python_version(), "numpy": np.__version__, "onnxruntime": ort.__version__,
                            "psutil": psutil.__version__, "tokenizers": tokenizers.__version__},
            "cold": {key: round(value, 2) for key, value in cold.items()},
            "warm": {k: latency(v) for k, v in samples.items()}, "batch": batch,
            "rss_loaded_mib": rss_loaded, "peak_rss_mib": peak, "native_minilm_parity": check,
            "tokens_including_specials_before_truncation": {
                "docs": length_stats(texts, model.passage_prefix),
                "queries": length_stats([q["text"] for q in queries], model.query_prefix),
                "batch_chunks": length_stats(chunks, model.passage_prefix)},
            "rankings": rankings}


def groups(docs, queries):
    langs = {d["id"]: d["lang"] for d in docs}
    result = {"overall": queries}
    result.update({k: [q for q in queries if q["kind"] == k] for k in KINDS})
    for lang in ("pt", "en"):
        result[f"all_{lang}_to_{lang}"] = [q for q in queries if q["lang"] == langs[q["gold"]] == lang]
    return result


def recall(hits, n):
    h1, h3 = hits
    return {"hits_at_1": h1, "hits_at_3": h3, "recall_at_1": round(h1 / n, 6), "recall_at_3": round(h3 / n, 6)}


def summarize(rows, selection):
    result = {}
    for group, queries in selection.items():
        if not queries:
            raise ValueError(f"Empty group: {group}")
        stats = {"n": len(queries)}
        for j, name in enumerate(METHODS):
            hits = [sum(q["gold"] in rows[q["id"]][j][:k] for q in queries) for k in (1, 3)]
            stats[name] = recall(hits, len(queries))
        result[group] = stats
    return result


def verify(report, docs, queries):
    """Independent audit: scan documents, use exact rational RRF, recount from gold ranks."""
    from fractions import Fraction
    if report["fixture_sha256"] != text_digest(FIXTURE) or report["ranking_columns"] != list(METHODS):
        raise ValueError("Evidence is for a different fixture or ranking schema")
    ids = [d["id"] for d in docs]
    bags = [Counter(terms(d["text"])[:DOC_TOKENS]) for d in docs]
    lengths = [bag.total() for bag in bags]
    avg = statistics.mean(lengths)
    rows = report["top3"]
    if set(rows) != {q["id"] for q in queries}:
        raise ValueError("Judgments and evidence cover different queries")
    for q in queries:
        row = rows[q["id"]]
        if len(row) != len(METHODS) or any(len(r) != len(set(r)) or not set(r) <= set(ids) for r in row):
            raise ValueError(f"Invalid rankings: {q['id']}")
        lex, md, mh, ed, eh = row
        qw = list(dict.fromkeys(terms(q["text"])[:QUERY_TOKENS]))
        idf = {w: math.log1p((len(ids) - df + .5) / (df + .5)) for w in qw
               if (df := sum(w in bag for bag in bags))}
        scores = [sum(idf[w] * bag[w] * (K1 + 1) / (bag[w] + K1 * (1 - B + B * dl / avg))
                      for w in idf if w in bag) for bag, dl in zip(bags, lengths)]
        expected = sorted((i for i, s in enumerate(scores) if s > 0), key=lambda i: (-scores[i], ids[i]))
        if lex != [ids[i] for i in expected[:DEPTH]]:
            raise ValueError(f"Independent BM25 disagrees: {q['id']}")
        for dense, hybrid in ((md, mh), (ed, eh)):
            if len(dense) != DEPTH:
                raise ValueError(f"Incomplete dense ranking: {q['id']}")
            def rrf_key(doc):
                score = sum(Fraction(1, 2 * (12 + r.index(doc) + 1)) for r in (dense, lex) if doc in r)
                return -score, dense.index(doc) if doc in dense else DEPTH, doc
            if hybrid != sorted(set(dense + lex), key=rrf_key)[:DEPTH]:
                raise ValueError(f"Independent fusion disagrees: {q['id']}")
    for group, subset in groups(docs, queries).items():
        stats = report["quality"][group]
        if stats["n"] != len(subset):
            raise ValueError(f"Incorrect denominator: {group}")
        for j, method in enumerate(METHODS):
            ranks = Counter(rank for q in subset for rank, doc in enumerate(rows[q["id"]][j], 1) if doc == q["gold"])
            if stats[method] != recall((ranks[1], ranks[1] + ranks[2] + ranks[3]), len(subset)):
                raise ValueError(f"Incorrect recall: {group} {method}")


def self_test():
    import unittest
    import numpy as np
    test = unittest.TestCase()
    test.assertEqual(terms("REVISÃO: vTr-240B CX_07-R bin.sync.04, 07:04, 4,5 e 2.8."),
                     ["revisao", "vtr-240b", "cx_07-r", "bin.sync.04", "07:04", "4,5", "e", "2.8"])
    index = BM25(["lata lisa", "lata lata", "rótulo verde", "VTR-240B"])
    test.assertEqual(index.rank("LATA"), [1, 0])
    test.assertEqual(index.rank("rotulo"), [2])
    test.assertEqual(index.rank("vtr-204b"), [])
    test.assertEqual(fuse([0, 1, 2], []), [0, 1, 2])
    test.assertEqual(fuse([0, 1, 2], [2, 1]), [2, 1, 0])
    test.assertEqual(fuse([2, 0, 1], [0, 2]), [2, 0, 1])
    hidden = np.array([[[3, 0], [0, 4], [999, 999]], [[-2, 0], [100, 100], [99, 99]]], dtype=np.float32)
    np.testing.assert_allclose(pool(hidden, np.array([[1, 1, 0], [1, 0, 0]])), [[.6, .8], [-1, 0]], atol=1e-6)
    q = [{"id": str(i), "gold": "a"} for i in range(4)]
    rows = {str(i): [r] * len(METHODS) for i, r in enumerate((["a"], ["b", "a"], ["c", "b", "a"], []))}
    test.assertEqual(summarize(rows, {"toy": q})["toy"]["e5_hybrid"],
                     {"hits_at_1": 1, "hits_at_3": 3, "recall_at_1": .25, "recall_at_3": .75})
    docs, queries = fixture()
    test.assertEqual(Counter(q["kind"] for q in queries), {k: 8 for k in KINDS})
    test.assertEqual(Counter(d["lang"] for d in docs), {"en": 32, "pt": 32})
    test.assertEqual(len(set(timing_chunks(docs))), 32)
    print("PASS: literal/accent handling, BM25 hits, RRF overlap/ties, masked pooling, recall and fixture.")


def print_tables(report):
    print("Quality: hits@1/hits@3 (one gold per query; divide by n for recall)")
    print(f"{'slice':<17} {'n':>3} " + " ".join(f"{m:>14}" for m in METHODS))
    for group, stats in report["quality"].items():
        pairs = [f"{stats[m]['hits_at_1']}/{stats[m]['hits_at_3']}" for m in METHODS]
        print(f"{group:<17} {stats['n']:3} " + " ".join(f"{p:>14}" for p in pairs))
    for name, r in report["runs"].items():
        print(f"\n{name}: cold (ms): {r['cold']}")
        print(f"warm single queries (ms): {r['warm']}")
        print(f"warm passage batches: {r['batch']}")
        print(f"RSS loaded / process peak: {r['rss_loaded_mib']} / {r['peak_rss_mib']} MiB")
        if r["native_minilm_parity"]:
            print(f"native FP32 parity: {r['native_minilm_parity']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--hub", type=Path, default=Path(os.getenv("HF_HUB_CACHE",
                        Path(os.getenv("HF_HOME", Path.home() / ".cache/huggingface")) / "hub")),
                        help="local Hugging Face hub cache containing the two pinned snapshots")
    parser.add_argument("--threads", type=int, choices=(1, 2), default=1)
    parser.add_argument("--repeats", type=int, choices=range(1, 6), default=3, help="32-chunk passes per batch size")
    parser.add_argument("--output", type=Path, help="save the complete report and all top-three rankings")
    parser.add_argument("--check-minilm", action="store_true", help="also compare FP32 ONNX to native SentenceTransformer")
    parser.add_argument("--self-test", action="store_true", help="check hand-worked examples without model weights")
    parser.add_argument("--verify", type=Path, help="independently audit saved rankings and scores without models")
    parser.add_argument("--worker", choices=MODELS, help=argparse.SUPPRESS)
    parser.add_argument("--spawn", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    limits(args.threads)
    if args.worker:
        print(json.dumps(worker(args), allow_nan=False))
        return
    if args.self_test:
        self_test()
        return
    docs, queries = fixture()
    if args.verify:
        report = json.loads(args.verify.read_text(encoding="utf-8"))
        verify(report, docs, queries)
        print(f"PASS: independent BM25, exact RRF and recall for {len(queries)} queries, {len(METHODS)} methods.")
        return
    runs, ranks = {}, {}
    for name in MODELS:
        cmd = [sys.executable, "-B", str(HERE), "--worker", name, "--hub", str(args.hub),
               "--threads", str(args.threads), "--repeats", str(args.repeats)]
        if args.check_minilm and name == "minilm":
            cmd.append("--check-minilm")
        print(f"Running {name} on CPU ({args.threads} thread(s)) ...", file=sys.stderr, flush=True)
        child = subprocess.run([*cmd, "--spawn", str(perf_counter_ns())], check=True, stdout=subprocess.PIPE)
        run = json.loads(child.stdout)
        ranks[name] = run.pop("rankings")
        runs[name] = run
    rows = {}
    for q in queries:
        qid = q["id"]
        lex, *mini = ranks["minilm"][qid]
        other, *e5 = ranks["e5"][qid]
        if lex != other:
            raise ValueError("Lexical index differed across isolated workers")
        rows[qid] = [lex, *mini, *e5]
    report = {
        "schema": 1, "fixture": FIXTURE.name, "fixture_sha256": text_digest(FIXTURE),
        "benchmark_sha256": text_digest(HERE), "documents": len(docs), "queries": len(queries),
        "settings": {"intra_threads": args.threads, "inter_threads": 1, "tokenizer_parallel": False,
                     "provider": "CPUExecutionProvider", "cpu_arena": False, "spinning": False,
                     "process_order": list(MODELS), "cold_samples_per_model": 1, "os_cache": "untouched",
                     "corpus_batch": 32, "warm_query_batch": 1, "batch_chunks": 32, "batch_passes": args.repeats,
                     "timing_workload": "Same ~900-character PT/EN composites, throughput only. Tokenization, forward pass and pooling included.",
                     "retrieval": "Text only; cosine by exact dot over precomputed unit vectors. No threshold, ANN, reranking or candidate re-encoding.",
                     "bm25": {"k1": K1, "b": B, "max_docs": MAX_DOCS, "doc_tokens": DOC_TOKENS, "query_tokens": QUERY_TOKENS},
                     "fusion": {"rank_depth_per_branch": DEPTH, "c": RRF_C, "lexical_weight": LEX_WEIGHT,
                                "ties": "Branch: doc ID. Fused: dense order, then doc ID. No lexical rank for non-hits."},
                     "recall": "Single gold per query; @1 and @3 are prefixes of the same top-3 search.",
                     "memory": "OS process RSS high-water through the last timed batch, including runtime; excludes native parity.",
                     "scope": "Synthetic, balanced slices; neither a traffic sample nor a live app benchmark."},
        "runs": runs, "quality": summarize(rows, groups(docs, queries)), "ranking_columns": list(METHODS), "top3": rows,
    }
    verify(report, docs, queries)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print_tables(report)


if __name__ == "__main__":
    main()
