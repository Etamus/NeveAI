"""Cross-check isolated words using local Sortformer posteriors, preserving recording-wide IDs."""
from functools import lru_cache
import logging
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

REPO = "ardaminsin/diar_streaming_sortformer_4spk-v2.1-onnx"
REVISION = "a274d1d4033c58f9ba508a4189ecc79995a8d55d"
FRAME = .08
WINDOW = 120
log = logging.getLogger(__name__)


def model_paths(cache, local_only=False):
    from huggingface_hub import hf_hub_download
    from huggingface_hub.errors import LocalEntryNotFoundError
    result = []
    for name in ("mel.onnx","step.onnx","LICENSE","NOTICE"):
        args = dict(repo_id=REPO, revision=REVISION, filename=name, cache_dir=str(cache))
        try:
            path = hf_hub_download(**args, local_files_only=True)
        except LocalEntryNotFoundError:
            if local_only: raise
            path = hf_hub_download(**args)
        if name.endswith(".onnx"): result.append(path)
    return result


@lru_cache(maxsize=1)
def sessions(cache):
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    return [ort.InferenceSession(p,opts,providers=["CPUExecutionProvider"]) for p in model_paths(cache)]


def revise_words(cues, probabilities, offset, left, right, samples=None, phrase_encoder=None):
    labels = sorted({c["speaker"] for c in cues if c.get("speaker") is not None})
    if not 2 <= len(labels) <= 4:
        return
    n = len(probabilities)
    votes = np.zeros((len(labels),4))
    evidence = []
    for c in cues:
        lo = max(0,int(np.floor((c["start"]-offset)/FRAME)))
        hi = min(n,int(np.ceil((c["end"]-offset)/FRAME)))
        if lo >= hi:
            continue
        edges = offset + np.arange(lo,hi)*FRAME
        durations = np.maximum(0,np.minimum(c["end"],edges+FRAME)-np.maximum(c["start"],edges))
        if durations.sum() <= 0: continue
        sums = durations @ probabilities[lo:hi]
        if c.get("speaker") is not None: votes[labels.index(c["speaker"])] += sums
        evidence.append((c,sums/durations.sum(),lo,hi))
    rows,cols = linear_sum_assignment(-votes)
    # An arbitrary slot assignment when no supporting speech exists is not evidence.
    mapping = {col:labels[row] for row,col in zip(rows,cols)
               if votes[row,col] >= .45 and votes[row,col] >= .23*votes[row].sum()}
    for c,p,lo,hi in evidence:
        if not left <= (c["start"]+c["end"])/2 < right: continue
        second,top = np.argsort(p)[-2:]
        known = c.get("speaker") is not None
        if known and hi-lo <= 4:
            # A frame model's transition can lag a consonant by several frames.
            # Do not overturn a short word at an unstable change of speaker.
            near = probabilities[max(0,lo-2):min(n,hi+2)]
            if np.any(near.argmax(axis=1) != top):
                continue
        if top in mapping and p[top] >= (.52 if known else .32) and p[top]-p[second] >= (.15 if known else .08):
            c["speaker"] = mapping[top]
    if phrase_encoder is not None:
        review_phrases(evidence,mapping,phrase_encoder,left,right)
    if samples is not None:
        # The listen button should preview a sustained, unambiguous example of
        # the final speaker, not the primary pass's possibly mislabelled clip.
        runner_up = np.partition(probabilities,-2,axis=1)[:,-2]
        for slot,label in mapping.items():
            track = probabilities[:,slot]
            good = (track >= .68) & (track-runner_up >= .22)
            for begin,end in np.flatnonzero(np.diff(np.r_[False,good,False])).reshape(-1,2):
                lo,hi = max(left,offset+begin*FRAME),min(right,offset+end*FRAME)
                if hi-lo < 1.5: continue
                span = min(3.,hi-lo)
                quality = span * track[begin:end].mean()
                if quality > samples.get(label,(0,None))[0]:
                    mid=(lo+hi)/2
                    samples[label]=(quality,[mid-span/2,mid+span/2])


def review_phrases(evidence,mapping,embed,left,right):
    """Check brief utterances against other utterances in the same recording window."""
    groups = []
    for item in evidence:
        c=item[0]
        prev=groups[-1][-1][0] if groups else None
        if (not prev or "existingIndex" in c or "existingIndex" in prev
                or prev["text"].rstrip().endswith((".","?","!","。","？","！")) or c["start"]-prev["end"]>.8):
            groups.append([])
        groups[-1].append(item)
    anchors = {slot:[] for slot in mapping}
    candidates=[]
    for group in groups:
        a,b=group[0][0]["start"],group[-1][0]["end"]
        if not .16<=b-a<=6: continue
        q=np.average([p for c,p,_,_ in group],axis=0,weights=[max(.001,c["end"]-c["start"]) for c,_,_,_ in group])
        order=np.argsort(q)
        slot=order[-1]
        if slot not in mapping or q[slot]<.28: continue
        v=embed(a,b)
        if v is None: continue
        k=len(candidates)
        candidates.append((group,q,v))
        if b-a>=.7 and q[slot]>=.43 and q[slot]-q[order[-2]]>=.08:
            anchors[slot].append((k,v))
    for k,(group,q,v) in enumerate(candidates):
        sims=[]
        for slot,refs in anchors.items():
            values=sorted((x@v for j,x in refs if j!=k),reverse=True)
            if len(values)>=2: sims.append((np.mean(values[:2]),slot))
        if len(sims)<2: continue
        sims.sort(reverse=True)
        sim,slot=sims[0]
        if sim<.26 or sim-sims[1][0]<.045 or q[slot]<.29: continue
        if q.max()-q[slot]>.23 or (slot!=q.argmax() and sim-sims[1][0]<.15): continue
        if len(group)==1 and group[0][0].get("speaker") is not None:
            # Without neighbouring words this stage adds no phrase context.
            continue
        for c,p,_,_ in group:
            if not left <= (c["start"]+c["end"])/2 < right: continue
            # Punctuation can miss a speaker change. Keep sustained competing evidence.
            if p.max()-p[slot]>.48 and c["end"]-c["start"]>.32: continue
            c["speaker"]=mapping[slot]


def review(path, cues, cache, work, start, end, extract, count=None, previews=None):
    from faster_whisper.audio import decode_audio
    from bisect import bisect_left
    if count == 1 or len({c["speaker"] for c in cues if "speaker" in c}) < 2:
        return
    starts = [c["start"] for c in cues]
    models = None
    encoder = None
    samples = {}
    left = start
    while left < end:
        right = min(end,left+WINDOW)
        a,b = max(start,left-6),min(end,right+6)
        batch = cues[bisect_left(starts,a):bisect_left(starts,b)]
        left_voices = {c["speaker"] for c in batch if "speaker" in c}
        if 2 <= len(left_voices) <= 4:
            try:
                if models is None: models = sessions(str(cache))
                wav = Path(work)/"speaker-review.wav"
                extract(path,a,b,wav)
                audio = decode_audio(str(wav))
                features,length = models[0].run(None,{"audio":audio[None,:]})
                empty = np.empty((1,0,512),np.float32)
                probs = models[1].run(["preds"],dict(chunk=features.transpose(0,2,1),chunk_lengths=length,
                                                   spkcache=empty,fifo=empty))[0][0]
                if encoder is None:
                    import sherpa_onnx as so
                    from neveai.utils.video_edit_speakers import model_paths as primary_paths
                    encoder=so.SpeakerEmbeddingExtractor(so.SpeakerEmbeddingExtractorConfig(model=primary_paths(Path(cache))[1],num_threads=2))
                def embed(lo,hi):
                    stream=encoder.create_stream()
                    stream.accept_waveform(16000,audio[max(0,round((lo-a)*16000)):round((hi-a)*16000)])
                    stream.input_finished()
                    if not encoder.is_ready(stream): return None
                    v=np.asarray(encoder.compute(stream))
                    norm=np.linalg.norm(v)
                    return v/norm if np.isfinite(norm) and norm>1e-6 else None
                revise_words(batch,probs,a,left,right,samples,embed)
            except Exception:
                # Keep the primary diarization usable offline or on a constrained CPU.
                log.warning("Secondary speaker review unavailable; keeping primary labels",exc_info=True)
                return
        left = right
    if previews is not None:
        previews.update({label:span for label,(_,span) in samples.items()})
