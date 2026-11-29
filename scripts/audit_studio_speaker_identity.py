"""Evaluate local WAV/RTTM pairs on isolated reference speech; never used by the app."""
import sys
from pathlib import Path
import numpy as np
from scipy.optimize import linear_sum_assignment

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from neveai.utils.video_edit_speakers import SessionSpeakers
from faster_whisper.audio import decode_audio


def score(reference, predicted):
    names = sorted({s for _, _, s in reference})
    ids = sorted({s for _, _, s in predicted})
    ticks = np.arange(.025, max(b for _, b, _ in reference), .05)
    def tracks(turns, labels):
        arr = np.zeros((len(ticks),len(labels)), bool)
        for a,b,s in turns:
            arr[np.searchsorted(ticks,a):np.searchsorted(ticks,b),labels.index(s)] = True
        return arr
    truth, hyp = tracks(reference,names), tracks(predicted,ids)
    clean = truth.sum(axis=1)==1
    for a,b,_ in reference:
        for t in (a,b):
            clean[np.searchsorted(ticks,t-.25):np.searchsorted(ticks,t+.25)] = False
    both = clean & (hyp.sum(axis=1)==1)
    cm = truth[both].astype(int).T @ hyp[both].astype(int)
    correct = cm[linear_sum_assignment(-cm)].sum()
    return dict(ref=len(names),hyp=len(ids),seconds=round(clean.sum()*.05,1),
                correct=round(100*correct/max(1,clean.sum()),1),
                confused=round(100*(both.sum()-correct)/max(1,clean.sum()),1))


if __name__ == "__main__":
    from time import monotonic
    session=SessionSpeakers(ROOT/"backend/data/cache/video_edit_speakers")
    from tempfile import TemporaryDirectory
    from neveai.utils.video_edit_speakers import label_words
    import wave
    def extract_audio(path,a,b,dest):
        with wave.open(str(path),"rb") as f, wave.open(str(dest),"wb") as out:
            out.setparams(f.getparams())
            f.setpos(round(a*f.getframerate()))
            out.writeframes(f.readframes(round((b-a)*f.getframerate())))
    from neveai.utils.studio_speaker_review import review
    for path in sorted(Path(sys.argv[1]).glob("*.wav")):
        ref=[(float(f[3]),float(f[3])+float(f[4]),f[7]) for row in path.with_suffix(".rttm").read_text().splitlines() if (f:=row.split()) and f[0]=="SPEAKER"]
        session.observations.clear()
        start=monotonic()
        with TemporaryDirectory() as work:
            wav=Path(work)/"excerpt.wav"
            extract_audio(path,0,120,wav)
            end=len(decode_audio(str(wav)))/16000
            ref=[(a,min(end,b),s) for a,b,s in ref if a<end]
            raw=session.turns(wav,0,0,end)
            turns=session.resolve(raw)
            # Fixed observation intervals, independent of the reference speaker labels.
            cues=label_words([dict(start=t,end=min(t+.32,end),text="x") for t in np.arange(0,end,.32)],
                             turns,group=False)
            def measure():
                return score(ref,[(c["start"],c["end"],c["speaker"]) for c in cues if "speaker" in c])
            before=measure()
            review(wav,cues,ROOT/"backend/data/cache/video_edit_speakers",work,0,end,extract_audio)
            print(path.stem,before,"review",measure(),"wall",round(monotonic()-start,1),flush=True)
