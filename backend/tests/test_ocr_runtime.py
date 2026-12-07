import hashlib
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from importlib import metadata
from threading import Barrier
from types import SimpleNamespace

import numpy as np
import pytest

from neveai.retrieval import ocr_runtime as rt


@pytest.fixture(autouse=True)
def fresh_runner(monkeypatch):
    monkeypatch.setattr(rt, "_runner", None)


def test_lazy_rgb_contract_and_shared_runner(monkeypatch):
    calls = []
    quad = [[0, 0], [3, 0], [3, 2], [0, 2]]

    def select():
        calls.append("init")

        def run(bgr):
            assert bgr.flags.c_contiguous
            assert bgr[0, 0].tolist() == [30, 20, 10]
            calls.append("ocr")
            return [[quad, "R$ 1.234,56", 0.91]], [0.1, 0.2, 0.3]

        return run

    monkeypatch.setattr(rt, "_select_runner", select)
    a = rt.get_ocr_engine()
    b = rt.get_ocr_engine()
    assert a is b and calls == []
    rgb = np.full((4, 6, 3), [10, 20, 30], dtype=np.uint8)[:, ::2]
    assert a(rgb) == b(rgb) == ([[quad, "R$ 1.234,56", 0.91]], [0.1, 0.2, 0.3])
    assert calls == ["init", "ocr", "ocr"]
    assert rgb[0, 0].tolist() == [10, 20, 30]


@pytest.mark.parametrize("bad", [
    np.zeros((0, 1, 3), np.uint8), np.zeros((5, 5), np.uint8), np.zeros((5, 5, 4), np.uint8),
    np.zeros((5, 5, 3), np.float32), "https://example.invalid/not-an-image",
])
def test_reject_non_rgb_without_loading_a_backend(monkeypatch, bad):
    monkeypatch.setattr(rt, "_select_runner", lambda: pytest.fail("initialized for invalid input"))
    with pytest.raises(ValueError, match="uint8 RGB"):
        rt.get_ocr_engine()(bad)


def test_simultaneous_first_calls_share_one_session_and_inference(monkeypatch):
    events, start = [], Barrier(3)

    def run(_):
        events.append("enter")
        time.sleep(0.01)
        events.append("exit")
        return None, None

    def select():
        events.append("init")
        time.sleep(0.01)
        return run

    monkeypatch.setattr(rt, "_select_runner", select)
    rgb = np.zeros((5, 5, 3), np.uint8)

    def worker(_):
        start.wait(timeout=5)
        return rt.get_ocr_engine()(rgb)

    with ThreadPoolExecutor(3) as pool:
        assert list(pool.map(worker, range(3))) == [(None, None)] * 3
    assert events == ["init"] + ["enter", "exit"] * 3


def test_verified_assets_and_unknown_versions(monkeypatch, tmp_path):
    model = tmp_path / "model.onnx"
    digest = hashlib.sha256(b"good").hexdigest()
    monkeypatch.setattr(rt, "_MODELS", {"Rec": (model.name, 4, digest)})
    dist = SimpleNamespace(version="3.10.0", locate_file=lambda _: tmp_path)
    monkeypatch.setattr(rt, "distribution", lambda _: dist)
    with pytest.raises(FileNotFoundError):
        rt._modern_params()
    for bad in (b"x", b"evil"):
        model.write_bytes(bad)
        with pytest.raises(ValueError, match="verification"):
            rt._modern_params()
    model.write_bytes(b"good")
    assert rt._modern_params()["Rec.model_path"] == str(model)
    dist.version = "3.10.99"
    with pytest.raises(ValueError, match="Unverified rapidocr version"):
        rt._modern_params()


def test_initialization_failure_uses_legacy_once(monkeypatch, caplog):
    calls = []

    def bad_runner(_):
        calls.append("modern")
        raise OSError("unavailable ONNX session")

    def legacy_runner():
        calls.append("legacy")
        return lambda _: (None, None)

    monkeypatch.setattr(rt, "_modern_params", lambda: {})
    monkeypatch.setattr(rt, "_modern_runner", bad_runner)
    monkeypatch.setattr(rt, "_legacy_runner", legacy_runner)
    image = np.zeros((8, 8, 3), np.uint8)
    assert rt.get_ocr_engine()(image) == rt.get_ocr_engine()(image) == (None, None)
    assert calls == ["modern", "legacy"]
    assert caplog.text.count("using bundled legacy") == 1


def test_native_inference_failure_retries_same_page_once(monkeypatch):
    calls = []

    def modern(bgr):
        calls.append(("modern", bgr[0, 0].tolist()))
        raise rt._ModernInferenceError("unsupported kernel")

    def legacy(bgr):
        calls.append(("legacy", bgr[0, 0].tolist()))
        return None, None

    monkeypatch.setattr(rt, "_select_runner", lambda: modern)
    monkeypatch.setattr(rt, "_legacy_runner", lambda: legacy)
    image = np.full((8, 8, 3), [11, 22, 33], np.uint8)
    assert rt.get_ocr_engine()(image) == rt.get_ocr_engine()(image) == (None, None)
    assert calls == [(name, [33, 22, 11]) for name in ("modern", "legacy", "legacy")]


@pytest.mark.parametrize("modern", [True, False], ids=["v6-small", "legacy-only"])
def test_real_offline_ocr_and_blank_page(monkeypatch, modern):
    from PIL import Image, ImageDraw, ImageFont

    attempts = []

    def no_network(*args, **kwargs):
        attempts.append(True)
        raise AssertionError("OCR attempted network access")

    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    if modern:
        pytest.importorskip("rapidocr")
        monkeypatch.setattr(rt, "_legacy_runner", lambda: pytest.fail("unexpected fallback"))
    else:
        pytest.importorskip("rapidocr_onnxruntime")

        def not_installed(_):
            raise metadata.PackageNotFoundError("rapidocr")

        monkeypatch.setattr(rt, "distribution", not_installed)

    im = Image.new("RGB", (640, 200), "white")
    blank = np.array(im)
    draw = ImageDraw.Draw(im)
    for name in ("arial.ttf", "DejaVuSans.ttf"):
        try:
            font = ImageFont.truetype(name, 36)
            break
        except OSError:
            continue
    else:
        pytest.skip("Unicode OCR fixture needs Arial or DejaVu Sans")
    draw.text((35, 25), "Total R$ 1.234,56", font=font, fill="#102644")
    draw.text((35, 115), "S\u00e3o Jo\u00e3o", font=font, fill="black")
    engine = rt.get_ocr_engine()
    assert not engine(blank)[0]
    hits, _ = engine(np.array(im))
    assert len(hits) == 2
    assert hits[0][1].replace(" ", "") == "TotalR$1.234,56"
    if modern:
        assert hits[1][1].replace(" ", "") == "S\u00e3oJo\u00e3o"
    for box, text, score in hits:
        assert np.array(box).shape == (4, 2)
        assert all(0 <= x <= im.width and 0 <= y <= im.height for x, y in box)
        assert text and 0 < score <= 1
    assert not engine(blank)[0]
    assert attempts == []
