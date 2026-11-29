from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from neveai.utils.video_edit_speakers import acoustic_boundary


@pytest.mark.parametrize("change", [1.05, 1.6, 2, 2.95])
def test_duration_weighted_voice_mixtures(change):
    def embedding(lo, hi):
        share = np.clip((change-lo)/(hi-lo), 0, 1)
        v = np.array([share, 1-share])
        return v / np.linalg.norm(v)

    assert acoustic_boundary(0, 4, embedding) == pytest.approx(change, abs=.06)


def test_abstains_without_contrast_or_support():
    voice = np.array([1., 0.])
    assert acoustic_boundary(3, 4, lambda *_: pytest.fail("too short")) is None
    assert acoustic_boundary(3, 7, lambda *_: voice) is None
    assert acoustic_boundary(3, 7, lambda lo, hi: voice if lo == 3 else None) is None
    assert acoustic_boundary(3, 7, lambda lo, hi:
                             voice if lo == 3 else voice[::-1] if hi == 7 else None) is None


def test_local_spliced_speech():
    """Exercise the real encoder on known joins, independently of the diarizer."""
    pytest.importorskip("sherpa_onnx")
    pytest.importorskip("faster_whisper")
    from faster_whisper.audio import decode_audio
    from neveai.utils.video_edit_speakers import SessionSpeakers, model_paths
    from huggingface_hub.errors import LocalEntryNotFoundError

    cache = ROOT / "backend/data/cache/video_edit_speakers"
    path = ROOT / "logs/studio-speakers-fixture.wav"
    if not path.exists():
        pytest.skip("local speech fixture not installed")
    try:
        model_paths(cache)
    except LocalEntryNotFoundError:
        pytest.skip("speaker models not cached")
    encoder = SessionSpeakers(cache).encoder
    speech = decode_audio(str(path), sampling_rate=16000)
    first = speech[8000:8000+40000]
    second = speech[int(7.04*16000):int(9.18*16000)]
    errors, baseline = [], []
    for x, y in [(first, second), (second, first)]:
        for cut in [1.1, 1.5, 2.0]:
            audio = np.concatenate([x[:round(cut*16000)], y])
            end = len(audio)/16000

            def embedding(lo, hi):
                stream = encoder.create_stream()
                stream.accept_waveform(16000, audio[round(lo*16000):round(hi*16000)])
                stream.input_finished()
                v = np.asarray(encoder.compute(stream))
                return v / np.linalg.norm(v)

            mid = end/2
            old = mid if embedding(0, mid) @ embedding(mid, end) < .62 else None
            new = acoustic_boundary(0, end, embedding)
            errors.append(None if new is None else abs(new-cut))
            baseline.append(None if old is None else abs(old-cut))
    print("absolute errors (None = missed): midpoint", baseline, "localized", errors)
    detected = [e for e in errors if e is not None]
    paired = [(a,b) for a,b in zip(errors, baseline) if a is not None and b is not None]
    assert len(detected) == len(errors)
    assert np.mean(detected) < .25
    assert paired and sum(a for a,b in paired) < sum(b for a,b in paired)
