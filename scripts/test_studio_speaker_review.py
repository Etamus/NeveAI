from pathlib import Path
import sys
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from neveai.utils.studio_speaker_review import revise_words


def test_phrase_review_uses_separate_voice_examples_not_dictionary_words():
    from neveai.utils.studio_speaker_review import review_phrases
    items=[]
    # The same text is spoken by different people; only the acoustic data differs.
    owners=[0,1,1,0,1,0]
    for i,slot in enumerate(owners):
        p=np.eye(4)[slot]
        for j in range(2):
            c=dict(start=i*2+j*.4,end=i*2+(j+1)*.4,text="test." if j else "test",speaker=10+slot)
            if i==5 and not j: c["speaker"]=11
            items.append((c,p,0,1))
    review_phrases(items,{0:10,1:11},lambda a,b:np.eye(2)[owners[int(a//2)]],0,12)
    assert [c["speaker"] for c,*_ in items]==[s+10 for s in owners for j in range(2)]


def test_slot_permutation_repairs_missing_and_wrong_labels():
    for slots in [(1,3),(3,0)]:
        probs = np.zeros((100,4))
        probs[:50,slots[0]]=1
        probs[50:,slots[1]]=1
        cues=[dict(start=8+i,end=9+i,speaker=(8 if i<4 else 11)) for i in range(8)]
        cues[1].pop("speaker")
        cues[5]["speaker"]=8
        samples={}
        revise_words(cues,probs,8,8,16,samples)
        assert [c["speaker"] for c in cues]==[8]*4+[11]*4
        assert samples[8][1][1]<=12<=samples[11][1][0]


def test_do_not_replace_labels_for_more_than_four_voices():
    cues=[dict(start=i,end=i+1,speaker=30+i) for i in range(5)]
    revise_words(cues,np.ones((63,4)),0,0,5)
    assert [c["speaker"] for c in cues]==list(range(30,35))
