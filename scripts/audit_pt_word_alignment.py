"""Paired timing audit. Only the optional MF experiment requires praatio 6.2."""
import argparse
from difflib import SequenceMatcher
from io import BytesIO
import json
from pathlib import Path
import sys
import tarfile
from tempfile import TemporaryDirectory

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"backend"))
from neveai.utils.experimental_pt_alignment import align, emissions, review_pt_alignment, whisper_attention


def corpus(archive):
    from faster_whisper.audio import decode_audio
    from praatio.utilities.textgrid_io import parseTextgridStr

    blocks, ref = [], []
    cursor = 0
    with tarfile.open(archive) as f:
        files = sorted(n for n in f.getnames() if n.endswith(".wav") and not n.startswith("._"))
        for i in np.linspace(0,len(files)-1,10,dtype=int):
            name = files[i]
            gap = np.zeros(7200, np.float32)
            blocks.append(gap)
            cursor += len(gap)
            x = decode_audio(BytesIO(f.extractfile(name).read()))
            grid = parseTextgridStr(f.extractfile(name[:-4]+".TextGrid").read().decode("utf8"))
            tier = next(t for t in grid["tiers"] if t["name"] == "words")
            for a,b,label in tier["entries"]:
                if any(c.isalpha() for c in label):
                    ref.append(dict(text=label, start=cursor/16000+float(a), end=cursor/16000+float(b)))
            blocks.append(x)
            cursor += len(x)
    return np.concatenate(blocks), ref


def errors(ref, words):
    def keys(items):
        return ["".join(c for c in w["text"].lower() if c.isalpha()) for w in items]
    pairs = SequenceMatcher(None, keys(ref), keys(words), autojunk=False).get_matching_blocks()
    return [[words[j+k][edge]-ref[i+k][edge] for edge in ("start","end")]
            for i,j,n in pairs for k in range(n)]


def review_controls(audio, ref, wav, model_dir):
    """Isolate reference words; sham timestamps and +/-800 ms perturbations."""
    from scipy.io.wavfile import write

    pool = [w for w in ref if len(w["text"]) >= 3 and .25 <= w["end"]-w["start"] <= 1.]
    chunks, truth = [], []
    cursor = 0
    for k in np.linspace(0,len(pool)-1,min(16,len(pool)),dtype=int):
        w = pool[k]
        clip = audio[round(w["start"]*16000):round(w["end"]*16000)]
        chunks.extend((np.zeros(32000,np.float32),clip))
        cursor += 32000
        truth.append(dict(w,start=cursor/16000,end=(cursor+len(clip))/16000))
        cursor += len(clip)
    write(wav,16000,np.concatenate(chunks+[np.zeros(32000,np.float32)]))
    result = {}
    for mode in ("sham","shift"):
        words = [dict(w) for w in truth]
        if mode == "shift":
            for i,w in enumerate(words):
                for key in ("start","end"):
                    w[key] += (-1 if i%2 else 1)*.8
        proposals = {}
        for i in range(0,len(words),8):
            proposals.update(review_pt_alignment(wav,words,range(i,min(i+8,len(words))),
                                                 model_dir,language="pt"))
        moves = [abs(p["start"]+p["end"]-truth[i]["start"]-truth[i]["end"])/2
                 for i,p in proposals.items()]
        result[mode] = dict(total=len(words),proposals=len(moves),
                            center_within_150ms=sum(int(x<=.15) for x in moves))
    return result


def main():
    from faster_whisper.audio import decode_audio
    from scipy.io.wavfile import write
    from neveai.utils.video_edit import analyze_audio, whisper

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--mf", type=Path, nargs="*", default=[])
    parser.add_argument("--video", type=Path)
    parser.add_argument("--words", type=Path, help="Existing Studio word JSON for video only")
    parser.add_argument("--review-controls", action="store_true", help="Run only held-out perturbation controls")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    vocab = json.loads((args.model/"vocab.json").read_text(encoding="utf8"))
    cache = str(ROOT/"backend/data/cache/whisper/models")
    results = {}
    with TemporaryDirectory() as work:
        for p in [*([args.video] if args.video else []), *args.mf]:
            if p == args.video:
                audio, ref = decode_audio(str(p)), []
            else:
                audio, ref = corpus(p)
            wav = Path(work)/"audio.wav"
            if args.review_controls:
                if not ref:
                    parser.error("--review-controls requires MF archives, not video")
                results[p.name] = review_controls(audio,ref,wav,args.model)
                print(p.name,results[p.name],flush=True)
                args.output.write_text(json.dumps(results))
                continue
            write(wav, 16000, audio)
            if p == args.video and args.words:
                words = json.loads(args.words.read_text())
            else:
                words = analyze_audio(wav,len(audio)/16000,cache,True,True,studio_captions=True)["cues"]
            times, scores = emissions(audio,args.model/"onnx/model_q4.onnx")
            methods = {"studio": words, "attention": whisper_attention(audio,words,whisper(cache))}
            for radius in (.35,2.):
                methods[f"ctc_{radius}"] = align(words,times,scores,vocab,radius)
            results[p.name] = {"methods": methods, "ref": ref}
            if ref:
                for key,w in methods.items():
                    e = np.abs(errors(ref,w))
                    print(p.name,key,len(e),"/",len(ref),"mean absolute onset/end ms",
                          (1000*e.mean(axis=0)).round(1).tolist(),flush=True)
            args.output.write_text(json.dumps(results))


if __name__ == "__main__":
    main()
