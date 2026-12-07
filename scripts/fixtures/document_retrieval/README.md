# PT/EN document retrieval benchmark

**Decision from this run: keep MiniLM as the general default.** E5 INT8 improved
dense recall from 41.1%/60.7% to 57.1%/76.8% (@1/@3), especially in Portuguese.
The fixed hybrid improved from 42.9%/64.3% to 51.8%/75.0% when switching models,
but went from 15/20 to 14/20 English-only rank-one hits. E5 used 192 MiB more
peak RSS, took longer to serve a first result, and did not improve batch
throughput. These observations support evaluating opt-in E5 for PT-heavy use
on VNNI hosts, not replacing the default for unmeasured traffic.

## Quality

Each cell is the number of hits **@1 / @3**, both out of **n**. There is one
judged answer per query, so dividing by n gives recall. All 64 passages compete
for every query; there is no language filter. The final two rows are overlapping
language summaries, not extra queries.

| Slice | n | BM25 | MiniLM dense | MiniLM hybrid | E5 dense | E5 hybrid |
|---|---:|---:|---:|---:|---:|---:|
| All | 56 | 27/32 | 23/34 | 24/36 | 32/43 | 29/42 |
| Portuguese paraphrase | 8 | 1/4 | 0/1 | 1/2 | 5/6 | 3/6 |
| English paraphrase | 8 | 3/4 | 6/8 | 6/8 | 7/7 | 6/7 |
| Exact code | 8 | 8/8 | 7/8 | 8/8 | 7/8 | 7/8 |
| Numeric | 8 | 8/8 | 5/8 | 5/8 | 5/8 | 5/8 |
| Near-miss conditions | 8 | 7/8 | 4/7 | 4/8 | 6/8 | 6/8 |
| PT query, EN answer | 8 | 0/0 | 0/0 | 0/0 | 1/2 | 1/1 |
| EN query, PT answer | 8 | 0/0 | 1/2 | 0/2 | 1/4 | 1/4 |
| All PT query, PT answer | 20 | 12/16 | 8/12 | 9/14 | 15/18 | 13/18 |
| All EN query, EN answer | 20 | 15/16 | 14/20 | 15/20 | 15/19 | 14/19 |

On the same queries, switching from MiniLM to E5 dense gained 11 and lost 2
rank-one hits; switching hybrid models gained 7 and lost 2. Adding fusion to
E5 dense gained no rank-one hits and lost 3. BM25 alone retrieved every exact
code and every numeric answer first. Cross-language dense recall@3 rose from
2/16 to 6/16; neither model retrieved most cross-language answers in the top three.

## Cost

Same AMD Ryzen 7 9700X (AVX-512 VNNI detected), Windows, CPUExecutionProvider,
one inference/BLAS thread, sequential fresh workers at below-normal priority.
Cold is one **process-cold** observation per model, without clearing the OS
file cache. Warm single-query p50/p95 cover the 56 interactive query calls.

| Measurement | MiniLM FP32 O2 | E5-small INT8 VNNI |
|---|---:|---:|
| Model + tokenizer load | 90.5 ms | 597.2 ms |
| First query encode after load | 4.36 ms | 6.70 ms |
| Spawn to first query vector | 212 ms | 752 ms |
| Encode 64 short fixture passages, B32 | 433 ms | 576 ms |
| Build lexical index | 1.22 ms | 1.46 ms |
| Spawn to first hybrid result, including fresh index | 647 ms | 1,329 ms |
| Warm query encode p50/p95 | 2.61/3.96 ms | 3.88/5.13 ms |
| Warm dense retrieval p50/p95 | 2.62/3.97 ms | 3.92/5.17 ms |
| Warm hybrid retrieval p50/p95 | 2.67/4.01 ms | 4.02/5.27 ms |
| Warm B8, median batch time; passages/s | 235 ms; 34.00 | 230 ms; 33.55 |
| Warm B32, median batch time; passages/s | 1,117 ms; 28.64 | 1,198 ms; 26.70 |
| RSS just after load / OS process peak | 151.3/476.2 MiB | 426.0/667.9 MiB |

Throughput uses the same 32 roughly 900-character PT/EN composites at each
batch size (one shape warm-up, three full passes). Passages/s uses median
whole-pass time, not the median individual batch. MiniLM truncated 16/32
timing chunks at 256 tokens; E5 truncated 0/32 at 512. Neither model clipped a
quality passage or query. Times include tokenization, forward pass and pooling;
they do not estimate live app startup, vector DB I/O or concurrency.

## Reproduction

The [script](../../benchmark_document_retrieval.py) defaults to pinned local
Hugging Face snapshots. No downloads, personal files, app imports or existing
indexes are needed. MiniLM uses the cached FP32 O2 graph; E5 uses only the
official VNNI graph on a CPU that reports support. Both use their **root**
tokenizer, masked mean pooling and L2 normalization. E5 uses the literal
prefixes "query: " and "passage: "; MiniLM uses neither.

The [fixture](pt_en_v1.json) is hand-authored and fixed before scoring; labels,
language, IDs and foil IDs are never indexed. The reference BM25 folds case
and accents, keeps whole identifiers, scores hits only, and limits indexed
documents/terms. Both branches return up to three candidates. Weighted RRF uses
one-based ranks, c=12 and weight 0.5 per branch, with dense order breaking
fused ties. No fitted weights, threshold, reranker or candidate re-encoding.
The equal-sized slices are not an estimate of a production query distribution.

From the repository root in PowerShell:

~~~powershell
$py = ".\backend\neveai\venv\Scripts\python.exe"
& $py -B scripts/benchmark_document_retrieval.py --self-test
& $py -B scripts/benchmark_document_retrieval.py --threads 1 --repeats 3 --check-minilm --output "$env:TEMP\pt-en-retrieval.json"
& $py -B scripts/benchmark_document_retrieval.py --verify "$env:TEMP\pt-en-retrieval.json"
~~~

[Captured evidence](evidence.json) includes model/tokenizer hashes, runtime
versions, timing samples for each batch pass, recall fractions and all ordered
top threes. The verifier also works on that file with standard-library Python:
it independently scans the corpus for BM25, rebuilds RRF with exact fractions
and recounts the labeled ranks. The FP32 ONNX/native SentenceTransformer vector
check passed (four probes, max absolute difference 1.57e-7).

A separate one-thread dense replay used the cached native FP32
SentenceTransformer for MiniLM. For E5 it independently encoded each string,
right-padded with ID 1, averaged only the non-padding rows in float64 and
renormalized before cosine scoring. All 56 ordered top threes matched the
capture for each model (112/112); this replay is not included in timings or RSS.
