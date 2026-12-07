"""Small multilingual CPU encoder for new file indexes. Never used for chat memories."""
import asyncio
import logging
import os
import re
import threading
import time
from pathlib import Path

import psutil

log = logging.getLogger(__name__)
REPO = "intfloat/multilingual-e5-small"
REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
PROFILE = REPO + "@" + REVISION + ":int8-mean-v1"
MODEL = "onnx/model_qint8_avx512_vnni.onnx"
TOKENIZER = "tokenizer.json"
_GIB = 1024**3
_lock = threading.Lock()
_session = None
_idle_timer = None
_last_used = 0.0
_preparing = False
_retry_after = 0.0


def is_file_index(name):
    return isinstance(name, str) and bool(re.fullmatch(
        r"file-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", name
    ))


def _cpu_supported():
    try:
        # The upstream INT8 graph is published specifically for this instruction set.
        from numpy._core._multiarray_umath import __cpu_features__
        return bool(__cpu_features__.get("AVX512VNNI"))
    except (ImportError, AttributeError):
        return False


def _cached():
    from huggingface_hub import try_to_load_from_cache
    root = os.getenv("SENTENCE_TRANSFORMERS_HOME")
    paths = [try_to_load_from_cache(REPO, f, revision=REVISION, cache_dir=root) for f in (MODEL, TOKENIZER)]
    return paths if all(isinstance(p, str) and Path(p).is_file() for p in paths) else None


def _download():
    global _preparing, _retry_after
    try:
        from huggingface_hub import hf_hub_download
        for filename in (MODEL, TOKENIZER):
            hf_hub_download(REPO, filename, revision=REVISION, token=False,
                            cache_dir=os.getenv("SENTENCE_TRANSFORMERS_HOME"), etag_timeout=5)
    except Exception as exc:
        log.info("Optional document encoder unavailable (%s); retaining the configured encoder", type(exc).__name__)
    finally:
        with _lock:
            _preparing = False
            _retry_after = time.monotonic() + 3600


def profile_for_new_index(total_chars):
    global _preparing
    mode = os.getenv("NEVE_RAG_DOCUMENT_MODEL", "off").strip().lower()
    if mode not in {"auto", "cached", "e5"} or total_chars < 18000:
        return None
    try:
        ram = psutil.virtual_memory()
        if ram.total < 8 * _GIB or ram.available < 3 * _GIB or not _cpu_supported():
            return None
        if _cached():
            return PROFILE
        from neveai.env import OFFLINE_MODE
        from huggingface_hub.constants import HF_HUB_OFFLINE
        if mode == "e5" and not OFFLINE_MODE and not HF_HUB_OFFLINE:
            # Provision only on explicit opt-in. Never hold an upload waiting for a download.
            with _lock:
                if not _preparing and time.monotonic() >= _retry_after:
                    _preparing = True
                    threading.Thread(target=_download, daemon=True, name="rag-e5-prepare").start()
    except Exception as exc:
        log.debug("Document encoder capability check failed: %s", type(exc).__name__)
    return None


def _open_session():
    import onnxruntime as ort
    from tokenizers import Tokenizer

    paths = _cached()
    if not paths or not _cpu_supported() or psutil.virtual_memory().available < _GIB:
        raise RuntimeError("Multilingual document encoder unavailable")
    options = ort.SessionOptions()
    options.intra_op_num_threads = min(4, max(1, (psutil.cpu_count(logical=False) or 2) // 2))
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    session = ort.InferenceSession(paths[0], sess_options=options, providers=["CPUExecutionProvider"])
    tokenizer = Tokenizer.from_file(paths[1])
    tokenizer.enable_truncation(max_length=512)
    tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
    return tokenizer, session


def _release_if_idle():
    global _session, _idle_timer
    with _lock:
        _idle_timer = None
        remaining = 120 - (time.monotonic() - _last_used)
        if remaining <= 0:
            _session = None
        else:
            _schedule_release(remaining)


def _schedule_release(delay):
    global _idle_timer
    _idle_timer = threading.Timer(delay, _release_if_idle)
    _idle_timer.daemon = True
    _idle_timer.start()


def _encode_batch(values, query):
    global _session, _last_used
    import numpy as np

    with _lock:
        if _session is None:
            _session = _open_session()
        try:
            tokenizer, session = _session
            prefix = "query: " if query else "passage: "
            tokens = tokenizer.encode_batch([prefix + text for text in values])
            ids = np.asarray([t.ids for t in tokens], dtype=np.int64)
            mask = np.asarray([t.attention_mask for t in tokens], dtype=np.int64)
            states = session.run(["last_hidden_state"], {
                "input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)
            })[0]
            pooled = np.einsum("bth,bt->bh", states, mask.astype(np.float32))
            norms = np.linalg.norm(pooled, axis=1, keepdims=True)
            return (pooled / np.maximum(norms, 1e-12)).tolist()
        finally:
            _last_used = time.monotonic()
            if _idle_timer is None:
                _schedule_release(120)


async def encode(values, *, query):
    from neveai.retrieval.upload_progress import extraction_progress
    scalar = isinstance(values, str)
    values = [values] if scalar else values
    batch = 4 if psutil.virtual_memory().available < 3 * _GIB else 8
    vectors = []
    for start in range(0, len(values), batch):
        vectors.extend(await asyncio.to_thread(_encode_batch, values[start:start + batch], query))
        if not query:
            extraction_progress(50 + 25 * len(vectors) // len(values))
    return vectors[0] if scalar else vectors
