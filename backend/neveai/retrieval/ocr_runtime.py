"""Lazy, offline CPU OCR shared by document extractors."""

from __future__ import annotations

import hashlib
import logging
import os
from importlib.metadata import distribution
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    import numpy as np

log = logging.getLogger(__name__)
_lock = Lock()
_runner = None

# ONNX files inside RapidAI's 3.10.0 PyPI wheel, from its default_models.yaml.
_MODELS = {
    "Det": ("PP-OCRv6_det_small.onnx", 9929594,
            "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f"),
    "Cls": ("ch_ppocr_mobile_v2.0_cls_mobile.onnx", 585532,
            "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c"),
    "Rec": ("PP-OCRv6_rec_small.onnx", 21234383,
            "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884"),
}


class _ModernInferenceError(RuntimeError):
    """The ONNX session loaded but could not execute on this runtime."""


def _cpu_threads() -> int:
    import psutil

    try:
        available = len(psutil.Process().cpu_affinity())
    except (AttributeError, NotImplementedError, OSError, psutil.Error):
        available = os.cpu_count()
    return min(2, available or 1)


def _verified_model(path: Path, size: int, sha256: str) -> str:
    if path.stat().st_size == size:
        with path.open("rb") as model:
            if hashlib.file_digest(model, "sha256").hexdigest() == sha256:
                return str(path)
    raise ValueError(f"OCR model failed verification: {path.name}")


def _modern_params():
    dist = distribution("rapidocr")
    if dist.version != "3.10.0":
        raise ValueError(f"Unverified rapidocr version: {dist.version}")
    root = Path(dist.locate_file("rapidocr/models"))
    return {
        **{f"{stage}.model_path": _verified_model(root / name, size, digest)
           for stage, (name, size, digest) in _MODELS.items()},
        "Global.log_level": "error",
        "EngineConfig.onnxruntime.intra_op_num_threads": _cpu_threads(),
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        "EngineConfig.onnxruntime.enable_cpu_mem_arena": False,
        "EngineConfig.onnxruntime.use_cuda": False,
        "EngineConfig.onnxruntime.use_dml": False,
        "Det.limit_type": "max",
        "Det.limit_side_len": 960,
        "Rec.rec_batch_num": 1,
    }


def _modern_runner(params):
    from rapidocr import RapidOCR
    from rapidocr.inference_engine.onnxruntime.main import ONNXRuntimeError

    engine = RapidOCR(params=params)
    # 3.10 defers each session separately. Fail over at initialization, even
    # when the first page is blank and would otherwise only load the detector.
    engine._load_det_model()
    engine._load_cls_model()
    engine._load_rec_model()

    def recognize(bgr):
        try:
            out = engine(bgr)
        except ONNXRuntimeError as exc:
            raise _ModernInferenceError(str(exc)) from exc
        if not getattr(out, "txts", None):
            return None, None
        hits = [
            [quad.tolist(), text, float(score)]
            for quad, text, score in zip(out.boxes, out.txts, out.scores, strict=True)
        ]
        return hits, out.elapse_list

    return recognize


def _legacy_runner():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(
        intra_op_num_threads=_cpu_threads(), inter_op_num_threads=1,
        det_use_cuda=False, cls_use_cuda=False, rec_use_cuda=False,
        det_use_dml=False, cls_use_dml=False, rec_use_dml=False,
    )


def _select_runner():
    try:
        return _modern_runner(_modern_params())
    except Exception as exc:
        # Includes native loader/session errors; never retry a download or
        # downgrade a working engine merely because a page has no text.
        log.warning("RapidOCR 3.10 unavailable; using bundled legacy CPU OCR: %s", exc)
    return _legacy_runner()


def _recognize(rgb: np.ndarray):
    import numpy as np

    if (not isinstance(rgb, np.ndarray) or rgb.dtype != np.uint8 or rgb.ndim != 3
            or rgb.shape[2] != 3 or not rgb.size):
        raise ValueError("OCR expects a non-empty H x W x 3 uint8 RGB array")
    global _runner
    # RapidOCR mutates per-call state. Only one page buffers/runs at a time.
    with _lock:
        if _runner is None:
            _runner = _select_runner()
        bgr = np.ascontiguousarray(rgb[:, :, ::-1])
        try:
            return _runner(bgr)
        except _ModernInferenceError as exc:
            log.warning("RapidOCR ONNX inference failed; retrying on legacy CPU OCR: %s", exc)
        # Release the failed sessions before allocating the legacy sessions.
        _runner = None
        _runner = _legacy_runner()
        return _runner(bgr)


def get_ocr_engine() -> Callable[[np.ndarray], tuple]:
    """Return a process-shared callable: RGB ndarray -> (hits, timings).

    Hits are [four [x, y] pixel coordinates, text, confidence], or None
    when nothing was recognized. No OCR imports or model I/O until first use.
    """
    return _recognize
