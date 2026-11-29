import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from neveai.utils.studio_subtitles import compose_subtitles


def words(text, offset=0, step=.25, **attrs):
    return [dict(start=offset+i*step, end=offset+(i+1)*step, text=t, **attrs)
            for i, t in enumerate(text.split())]


def test_short_clause_and_final_word_stay_with_the_sentence():
    source = words("Hoje, finalmente, conseguimos terminar a primeira montagem.")
    cues = compose_subtitles(source, 6)
    assert [c["text"] for c in cues] == [" ".join(c["text"] for c in source)]
    assert cues[0]["start"] == 0 and cues[0]["end"] >= 1.15


def test_reading_time_respects_pauses_turns_and_selected_ranges():
    source = [*words("Oi!", speaker=1), *words("Sim.", .5, speaker=2),
              *words("Depois.", 4, speaker=2, _limit=4.6)]
    cues = compose_subtitles(source, 8)
    assert [(c["speaker"], c["text"]) for c in cues] == [(1,"Oi!"), (2,"Sim."), (2,"Depois.")]
    assert cues[0]["end"] == .5
    assert 1 <= cues[1]["end"] - .5 <= 1.15
    assert cues[2]["end"] == 4.6
    assert all("_limit" not in c for c in cues)


def test_filling_gaps_preserves_manual_cues_exactly():
    kept = dict(start=1, end=2, existingIndex=4, text="Edited!", speaker=2)
    result = compose_subtitles([*words("Before",_limit=.7), kept, *words("After",2.1)], 2.6)
    assert result[1] == kept
    assert result[0]["end"] == .7 and result[-1]["end"] == 2.6


def test_short_interjection_does_not_flash_between_words_from_the_same_speaker():
    source = words("Sim. Agora podemos continuar.",speaker=2)
    assert [c["text"] for c in compose_subtitles(source,2)] == ["Sim. Agora podemos continuar."]


def test_fast_continuous_speech_and_native_word_spacing():
    source = words(" ".join(["palavra"]*500), step=.09)
    cues = compose_subtitles(source, 45)
    assert " ".join(c["text"] for c in cues).split() == ["palavra"]*500
    assert all(len(c["text"]) <= 76 for c in cues)
    assert all(a["end"] <= b["start"] for a,b in zip(cues,cues[1:]))
    assert compose_subtitles(words("\u65e5 \u672c \u8a9e",_space=False),2)[0]["text"] == "\u65e5\u672c\u8a9e"


def test_reidentify_after_transcription_preserves_words_and_manual_edits():
    from neveai.utils.video_edit_assist import expand_aligned_cue
    original = dict(compose_subtitles(words("Quem chegou? Eu."), 2)[0], existingIndex=3)
    assert original["text"] == "Quem chegou? Eu."
    labeled = [dict(w, speaker=id_) for w,id_ in zip(expand_aligned_cue(original),(1,1,2))]
    parts = compose_subtitles(labeled, 2)
    assert [(p["_parent"],p["text"],p["speaker"]) for p in parts] == [(3,"Quem chegou?",1),(3,"Eu.",2)]
    edited = dict(original,text="Manual.")
    assert expand_aligned_cue(edited) == [edited]


def test_splice_repair_requires_agreement_on_both_sides():
    from types import SimpleNamespace
    from neveai.utils.video_edit import _verify_splice_words
    from unittest.mock import Mock

    def read(pairs):
        return ([SimpleNamespace(words=[SimpleNamespace(start=a, end=b, word=t)
                                        for a,b,t in pairs])], None)

    spans = [{"start":0, "end":32000}, {"start":80000, "end":100000}]
    source = [dict(text=t,start=a,end=b) for a,b,t in [
        (1.2,1.75,"Terminou."),(1.9,2.05,"Eu"),(5.2,5.4,"vou"),(5.4,5.7,"sair.")]]
    for prefix, ending, should_move in [
        ("eu","terminou",True), ("eu","Eu",False), ("agora","terminou",False)]:
        model = Mock()
        model.transcribe.side_effect = [
            read([(0,.42,prefix),(.43,.65,"vou"),(.65,.95,"sair!")]),
            read([(.2,.5,ending)])]
        items = [w.copy() for w in source]
        _verify_splice_words(model, bytes(120000), items, spans, "pt")
        assert (items[1]["start"] > 4.9) == should_move
        assert items[1]["end"] <= items[2]["start"]
        assert items[:1] + items[2:] == source[:1] + source[2:]
        assert [w["text"] for w in items] == [w["text"] for w in source]
        assert all(call.kwargs["language"] == "pt" and not call.kwargs["vad_filter"]
                   for call in model.transcribe.call_args_list)
