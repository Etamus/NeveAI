"""Offline comparison. Run as a script with --help; pytest requires no model downloads."""
import argparse
from collections import defaultdict
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
import tarfile
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def identity_scores(scores, owners):
    from scipy.stats import rankdata

    targets = np.arange(scores.shape[1])[None, :] == np.asarray(owners)[:, None]
    genuine, other = scores[targets], scores[~targets]
    ranks = rankdata(scores.ravel()).reshape(scores.shape)
    auc = (ranks[targets].sum()-len(genuine)*(len(genuine)+1)/2)/(len(genuine)*len(other))
    return dict(correct=int((scores.argmax(axis=1) == owners).sum()), queries=len(owners),
                auc=float(auc), genuine_median=float(np.median(genuine)),
                impostor_median=float(np.median(other)))


def test_identity_scores_counts_impostors_and_ties():
    scores = np.array([[1., 0.], [.5, .5]])
    result = identity_scores(scores, [0, 1])
    assert result["correct"] == 1
    assert result["auc"] == .875


def read_trials(archive):
    from faster_whisper.audio import decode_audio

    # Deterministic utterances per chapter. Never enroll and query on the same file.
    chapters = defaultdict(list)
    with tarfile.open(archive, "r|gz") as files:
        for f in files:
            if not f.isfile() or not f.name.endswith(".flac"):
                continue
            speaker, chapter, _ = Path(f.name).stem.split("-")
            examples = chapters[speaker, chapter]
            if len(examples) >= 5:
                continue
            audio = decode_audio(BytesIO(files.extractfile(f).read()), sampling_rate=16000)
            if len(audio) >= 51200:
                examples.append((f.name, audio))
    trials = []
    for speaker in sorted({s for s, _ in chapters}):
        groups = [chapters[k] for k in sorted(chapters) if k[0] == speaker and chapters[k]]
        if not groups:
            continue
        anchor = groups[0][0]
        others = [u for group in groups[1:] for u in group] + groups[0][1:]
        if len(others) >= 4:
            trials.append((anchor, others[:4]))
    if len(trials) < 2:
        raise ValueError("Insufficient distinct speakers or utterances")
    return trials


def vector(encoder, audio, seconds):
    n = round(16000*seconds)
    start = (len(audio)-n)//2
    stream = encoder.create_stream()
    stream.accept_waveform(16000, audio[start:start+n])
    stream.input_finished()
    v = np.asarray(encoder.compute(stream))
    return v / np.linalg.norm(v)


def score_encoder(encoder, trials):
    anchors = np.stack([vector(encoder, anchor[1], 3.2) for anchor, _ in trials])
    owners = np.repeat(np.arange(len(trials)), 4)
    return {seconds: identity_scores(
        np.stack([vector(encoder, audio, seconds) for _, query in trials for _, audio in query]) @ anchors.T,
        owners) for seconds in (1., 2.5)}


def read_rttm(path):
    ref = []
    for line in path.with_suffix(".rttm").read_text().splitlines():
        row = line.split()
        if row and row[0] == "SPEAKER":
            a, length = map(float, row[3:5])
            ref.append((a, a+length, row[7]))
    return ref


def clean_trials(ref):
    # At most one clip per reference row. Require a quarter-second collar
    # inside the row and clearance from any other annotation.
    by_speaker = defaultdict(list)
    for i, (a,b,s) in enumerate(ref):
        mid = (a+b)/2
        n = 1.0 if by_speaker[s] else 2.5
        lo, hi = mid-n/2, mid+n/2
        if lo-.25 < a or hi+.25 > b or len(by_speaker[s]) == 5:
            continue
        if any(x < hi+.25 and lo-.25 < y for j,(x,y,_) in enumerate(ref) if i != j):
            continue
        by_speaker[s].append((lo, hi))
    return [clips for clips in by_speaker.values() if clips]


def test_clean_trials_skip_overlap_and_do_not_reuse_enrollment():
    ref = [(0,4,"a"), (5,9,"b"), (7,8,"c"), (10,12,"a"), (13,18,"b")]
    assert clean_trials(ref) == [[(.75,3.25),(10.5,11.5)], [(14.25,16.75)]]


def isolated_trials(encoder, directory):
    from faster_whisper.audio import decode_audio

    result = {}
    for path in sorted(directory.glob("*.wav")):
        trials = clean_trials(read_rttm(path))
        audio = decode_audio(str(path), sampling_rate=16000)
        def embed(span):
            a,b = span
            lo, hi = round(16000*a), round(16000*b)
            return vector(encoder, audio[lo:hi], (hi-lo)/16000)
        queries = [(i,q) for i,clips in enumerate(trials) for q in clips[1:]]
        if len(trials) >= 2 and queries:
            gallery = np.stack([embed(c[0]) for c in trials])
            scores = np.stack([embed(q) for _,q in queries]) @ gallery.T
            result[path.stem] = dict(gallery=len(gallery), **identity_scores(scores,[i for i,_ in queries]))
    return result


def recording_trials(session, directory):
    from audit_studio_speaker_identity import score
    results = {}
    for path in sorted(directory.glob("*.wav")):
        ref = read_rttm(path)
        session.observations.clear()
        raw = session.turns(path, 0, 0, float("inf"))
        results[path.stem] = {
            mode: score(ref, session.resolve(raw, count))
            for mode, count in [("auto", None), ("fixed", len({s for _, _, s in ref}))]
        }
        print(path.stem, results[path.stem], flush=True)
    return results


def main():
    from neveai.utils import video_edit_speakers as speakers

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True, help="LibriSpeech test-clean.tar.gz")
    parser.add_argument("--video", type=Path, default=ROOT/"Teste.mp4")
    parser.add_argument("--candidate", type=Path, action="append", required=True)
    parser.add_argument("--rttm-dir", type=Path, help="Optional independent WAV/RTTM pairs")
    parser.add_argument("--output", type=Path, required=True, help="JSON including raw recording turns")
    args = parser.parse_args()
    from faster_whisper.audio import decode_audio
    import sherpa_onnx

    trials = read_trials(args.archive)
    cache = ROOT/"backend/data/cache/video_edit_speakers"
    seg, baseline = speakers.model_paths(cache)
    result = {"trials": [[a[0], [u[0] for u in q]] for a, q in trials], "models": {},
              "sherpa_onnx": sherpa_onnx.__version__,
              "pipeline_sha256": hashlib.sha256(Path(speakers.__file__).read_bytes()).hexdigest()}
    from scipy.io.wavfile import write
    with TemporaryDirectory() as work:
        audio = decode_audio(str(args.video), sampling_rate=16000)
        wav = Path(work)/"full.wav"
        write(wav, 16000, audio)
        result["duration"] = len(audio)/16000
        for model in [Path(baseline), *args.candidate]:
            with patch.object(speakers, "model_paths", return_value=(seg, str(model))):
                session = speakers.SessionSpeakers(cache)
            identity = score_encoder(session.encoder, trials)
            started = perf_counter()
            turns = session.resolve(session.turns(wav, 0, 0, len(audio)/16000))
            elapsed = perf_counter()-started
            stats = dict(identity=identity, speakers=len({k for _, _, k in turns}),
                         fragments=len(turns), labeled_seconds=sum(b-a for a,b,_ in turns),
                         wall_seconds=elapsed)
            print(model.name, json.dumps(stats), flush=True)
            with model.open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            result["models"][model.name] = dict(**stats, turns=turns, model_sha256=digest)
            if args.rttm_dir:
                result["models"][model.name]["isolated"] = isolated_trials(session.encoder, args.rttm_dir)
                result["models"][model.name]["recordings"] = recording_trials(session, args.rttm_dir)
            args.output.write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
