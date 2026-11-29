"""Offline Portuguese word-alignment experiment. Not used by Studio."""
import json
from pathlib import Path
import unicodedata

import numpy as np


def _session(model):
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    return ort.InferenceSession(str(model), opts, providers=["CPUExecutionProvider"])


def emissions(audio, model, *, session=None):
    """Run local wav2vec2 at native stride, discarding chunk-edge context."""
    from scipy.special import log_softmax

    session = session if session is not None else _session(model)
    parts, times = [], []
    rate, stride, receptive = 16000, 320, 400
    for start in range(0, len(audio), 12*rate):
        end = min(len(audio), start+12*rate)
        lo, hi = max(0, start-rate), min(len(audio), end+rate)
        x = audio[lo:hi].astype(np.float32)
        if len(x) < receptive:
            continue
        x = (x-x.mean())/np.sqrt(x.var()+1e-7)
        logits = session.run(None, {"input_values": x[None]})[0][0]
        centers = lo+np.arange(len(logits))*stride+receptive/2
        keep = (centers >= start) & (centers < end)
        times.append(centers[keep]/rate)
        parts.append(log_softmax(logits[keep], axis=1))
    return np.concatenate(times), np.concatenate(parts)


def align(words, times, scores, vocab, radius=2.):
    """Constrained CTC Viterbi. Return emission support, not display padding.

    Each word's characters must occur within radius of its ASR interval. Blank
    states can absorb pauses. Repeated characters require an intervening blank.
    """
    blank = vocab["<pad>"]
    tokens, owners = [], []
    for i, word in enumerate(words):
        chars = [c for c in unicodedata.normalize("NFC", word["text"].lower())
                 if c.isalpha() or c in "'-"]
        if not chars or any(c not in vocab for c in chars):
            raise ValueError(f"Unsupported word: {word['text']!r}")
        if tokens:
            tokens.append(vocab["|"])
            owners.append(-1)
        tokens.extend(vocab[c] for c in chars)
        owners.extend([i]*len(chars))
    if not tokens:
        return []
    states = np.full(2*len(tokens)+1, blank)
    states[1::2] = tokens
    lower = np.full(len(states), -np.inf)
    upper = np.full(len(states), np.inf)
    for i,k in enumerate(owners):
        if k >= 0:
            lower[2*i+1] = words[k]["start"]-radius
            upper[2*i+1] = words[k]["end"]+radius
    skip = np.zeros(len(states), bool)
    skip[2:] = (states[2:] != blank) & (states[2:] != states[:-2])
    dp = np.full(len(states), -np.inf)
    dp[0] = 0.
    back = np.empty((len(times),len(states)), np.uint8)
    for t,center in enumerate(times):
        one = np.r_[-np.inf, dp[:-1]]
        two = np.where(skip, np.r_[-np.inf, -np.inf, dp[:-2]], -np.inf)
        best = np.maximum(dp, one)
        back[t] = np.where(two > best, 2, one > dp)
        dp = np.maximum(best, two)+scores[t,states]
        dp[(center < lower) | (center > upper)] = -np.inf
    j = len(states)-1-int(dp[-2] > dp[-1])
    if not np.isfinite(dp[j]):
        raise ValueError("No feasible alignment in the allowed time band")
    path = np.empty(len(times), dtype=int)
    for t in range(len(times)-1,-1,-1):
        path[t] = j
        j -= int(back[t,j])
    token_frames = np.full(len(states), -1)
    token_frames[1::2] = owners
    which = token_frames[path]
    greedy = scores.argmax(axis=1)
    result = []
    for i,word in enumerate(words):
        frames = np.flatnonzero(which == i)
        result.append(dict(word, start=max(0., times[frames[0]]-.01),
                           end=times[frames[-1]]+.01,
                           greedy_support=float(np.mean(greedy[frames] == states[path[frames]])),
                           log_lift=float((scores[frames,states[path[frames]]]-scores[frames,blank]).sum()
                                          /owners.count(i))))
    return result


def align_local(audio, words, model_dir):
    model_dir = Path(model_dir)
    vocab = json.loads((model_dir/"vocab.json").read_text(encoding="utf-8"))
    times, scores = emissions(audio, model_dir/"onnx/model_q4.onnx")
    return align(words, times, scores, vocab)


def whisper_attention(audio, words, model):
    """Fixed transcript, local raw audio, no VAD silence concatenation."""
    from faster_whisper.tokenizer import Tokenizer
    from faster_whisper.audio import pad_or_trim

    tokenizer = Tokenizer(model.hf_tokenizer, model.model.is_multilingual,
                          task="transcribe", language="pt")
    runs = []
    for w in words:
        if (not runs or w["start"]-runs[-1][-1]["end"] >= .6
                or w["end"]-runs[-1][0]["start"] > 15):
            runs.append([])
        runs[-1].append(w)
    out = []
    for run in runs:
        lo = max(0, round(16000*(run[0]["start"]-.3)))
        hi = min(len(audio), round(16000*(run[-1]["end"]+.3)))
        features = model.feature_extractor(audio[lo:hi])
        encoded = model.encode(pad_or_trim(features))
        pieces = [tokenizer.encode(" "+w["text"]) for w in run]
        tokens = [t for piece in pieces for t in piece]
        result = model.model.align(encoded, tokenizer.sot_sequence, [tokens],
                                   (hi-lo)//160, median_filter_width=7)[0]
        indices, frames = np.asarray(result.alignments).T
        jumps = np.r_[True, np.diff(indices) != 0]
        edges = frames[jumps]/model.tokens_per_second + lo/16000
        word_edges = edges[np.r_[0, np.cumsum([len(p) for p in pieces])]]
        out.extend(dict(w,start=a,end=b) for w,a,b in zip(run,word_edges,word_edges[1:]))
    return out


def review_pt_alignment(path, words, suspect_indices, model_dir, *, language, verify=None):
    """Review up to eight suspects in caller priority order; never mutate words.

    path: local mono PCM16/float32 16 kHz WAV on the words' timebase. Returns
    {index: {start, end, greedy_support, gain, verified}} for stable major moves
    only. 'verified' is the caller's independent vote, NOT calibrated accuracy.
    Missing optional weights / unsuitable media return no proposals. No network.
    """
    from itertools import islice
    from scipy.io import wavfile

    if (language or "").lower().replace("_","-").split("-")[0] != "pt":
        return {}
    indices = list(dict.fromkeys(i for i in islice(suspect_indices,8)
                                 if isinstance(i,int) and 0 <= i < len(words)))
    model_dir = Path(model_dir)
    model = model_dir/"onnx/model_q4.onnx"
    vocabulary = model_dir/"vocab.json"
    if not indices or not model.is_file() or not vocabulary.is_file():
        return {}
    try:
        rate, samples = wavfile.read(path, mmap=True)
    except (OSError, ValueError):
        return {}
    if rate != 16000 or samples.ndim != 1 or samples.dtype not in (np.int16,np.float32):
        return {}
    vocab = json.loads(vocabulary.read_text(encoding="utf8"))
    session = None
    proposals = {}
    for i in indices:
        w = words[i]
        a,b = w["start"],w["end"]
        if not (0 <= a < b <= len(samples)/rate and b-a <= 1.5
                and 2 <= sum(c.isalpha() for c in w["text"]) <= 24):
            continue
        # A single word can move only into unoccupied time. Keep additional
        # acoustic context outside that interval but never align into it.
        low = max(0., a-1.6, words[i-1]["end"] if i else 0.)
        high = min(len(samples)/rate,b+1.6,words[i+1]["start"] if i+1<len(words) else np.inf)
        if max(a-low,high-b) < .4:
            continue
        if session is None:
            session = _session(model)
        candidates = []
        for pad in (.4,.9):
            lo = max(0,round((low-pad)*rate))
            hi = min(len(samples),round((high+pad)*rate))
            clip = samples[lo:hi].astype(np.float32)
            if len(clip) < 400 or not np.all(np.isfinite(clip)) or clip.std() < 1e-7:
                break
            t,s = emissions(clip,model,session=session)
            t += lo/rate
            mask = (t >= low+.01) & (t <= high-.01)
            try:
                new = align([w],t[mask],s[mask],vocab,2.)[0]
                old = align([w],t[mask],s[mask],vocab,.10)[0]
            except ValueError:
                break
            gain = new["log_lift"]-old["log_lift"]
            shift = abs(new["start"]+new["end"]-a-b)/2
            if not (.4 <= shift <= 1.6 and .10 <= new["end"]-new["start"] <= 1.5
                    and new["greedy_support"] >= .6 and gain >= 1.0):
                break
            candidates.append(dict(start=new["start"],end=new["end"],
                                   greedy_support=new["greedy_support"],gain=gain))
        if len(candidates) == 2 and all(abs(candidates[0][k]-candidates[1][k]) <= .12
                                        for k in ("start","end")):
            proposals[i] = candidates[0]
    conflicts = {i for i,p in proposals.items() for j,q in proposals.items()
                 if j != i and max(p["start"],q["start"]) < min(p["end"],q["end"])}
    return {i: dict(p,verified=bool(verify and verify(i,dict(words[i]),dict(p))))
            for i,p in proposals.items() if i not in conflicts}
