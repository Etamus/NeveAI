import asyncio
import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from neveai.utils.document_edit_planner import propose_document_edits
from neveai.utils.document_edits import DocumentEditError, apply_document_edits, inspect_document
from neveai.utils.document_markup import MarkupError, inspect_markup, read_markup
from neveai.utils.document_validation import validate_document_output


VTT = (b"\xef\xbb\xbfWEBVTT K123\r\nKind: captions\r\n\r\nNOTE K123\nprivate\n\n"
       b"STYLE\n::cue { color: blue; }\n\nREGION\nid:K123\n\nK123\r\n"
       b"00:01.125 --> 00:03.200 align:start position:20%\r\n"
       b"<v K123><b>K123 G456</b> &amp; <00:02.000>more\r\nnext line\n")
RTF = (br"{\rtf1\ansi\ansicpg1252{\fonttbl{\f0 Arial;}}{\info K123}"
       br"{\*\private K123}{\field{\*\fldinst K123}{\fldrslt K123}}"
       br"{\object{\*\objdata\bin3 }{\}}{\v K123}{\b K123 G456}\par "
       br"caf\'e9 \u-10179?\u-8704? \{ok\}}" + b"\r\n")


@pytest.mark.parametrize("fmt,source,visible", [
    ("rtf", RTF, "K123 G456\ncaf\xe9 \U0001f600 {ok}"),
    ("vtt", VTT, "K123 G456 & more\nnext line\n"),
])
def test_literal_edits_patch_only_selected_bytes(tmp_path, fmt, source, visible):
    path = tmp_path / ("original." + fmt)
    path.write_bytes(source)
    assert read_markup(path, fmt) == visible
    snap = inspect_document(source, fmt)
    for prompt, expected in [
        ('Troque "K123" por "N111".', b"N111 G456"),
        ('Insira "N111" depois de "K123".', b"K123 N111 G456"),
        ('Adicione "N111" antes de "K123".', b"N111 K123 G456"),
        ('Substitua no arquivo:\n- "K123" por "N111"\n- "G456" por "P222"', b"N111 P222"),
    ]:
        changes = asyncio.run(propose_document_edits(snap, prompt, None))
        data, report = apply_document_edits(snap, changes)
        assert data == source.replace(b"K123 G456", expected)
        assert report["changed_elements"] == 1
        assert fmt + "_structure" in validate_document_output(data, fmt, original_data=source)["checks"]
    assert path.read_bytes() == snap.data == source


@pytest.mark.parametrize("fmt,source,value,encoded", [
    ("vtt", VTT, '<v Ann> & <00:01.000>', b"&lt;v Ann&gt; &amp; &lt;00:01.000&gt;"),
    ("rtf", RTF, r"{\b hi}" + "\U0001f600", br"\{\\b hi\}\u-10179?\u-8704?"),
])
def test_replacement_cannot_inject_markup(fmt, source, value, encoded):
    snap = inspect_document(source, fmt)
    change = next(item for item in snap.elements if item["text"] == "K123 G456")
    data, _ = apply_document_edits(snap, [dict(id=change["id"], old_text=change["text"], new_text=value)])
    assert data == source.replace(b"K123 G456", encoded)
    assert value in inspect_markup(data, fmt)


@pytest.mark.parametrize("source,fmt", [
    (b"WEBVTT\n\ncue-id\nwrong timing\nK123", "vtt"),
    (b"WEBVTT\n\n00:02.000 --> 00:01.000\nK123", "vtt"),
    (b"WEBVTT\n\n00:01.000 --> 00:02.100\nK123\xff", "vtt"),
    (b"not WEBVTT", "vtt"),
    (br"{\rtf1\ansi K123", "rtf"),
    (br"{\rtf1{\pict\bin100 }}}", "rtf"),
    (br"{\rtf1 K123}outside", "rtf"),
    (br"{\rtf1{\unrecognized private}}", "rtf"),
    (br"{\rtf1\uc1\u-10179?}", "rtf"),
])
def test_malformed_or_unknown_input_is_not_raw_text(source, fmt):
    with pytest.raises(MarkupError):
        inspect_markup(source, fmt)
    with pytest.raises(DocumentEditError):
        inspect_document(source, fmt)


def test_preserve_ansi_and_unrelated_escapes_in_selected_run():
    source = br"{\rtf1\ansi\uc2 caf\'e9 \u946?? " + b"K123 \x96 end}"
    snap = inspect_document(source, "rtf")
    change = asyncio.run(propose_document_edits(snap, 'Replace "K123" with "\u2603".', None))
    data, _ = apply_document_edits(snap, change)
    assert data == source.replace(b"K123", br"\u9731??")
    assert inspect_markup(data, "rtf") == "caf\xe9 \u03b2 \u2603 \u2013 end"


def test_two_changes_preserve_interior_control_spelling():
    source = br"{\rtf1 A \emdash caf\'e9 B}"
    snap = inspect_document(source, "rtf")
    change = asyncio.run(propose_document_edits(snap, 'Substitua no arquivo:\n- "A" por "Z"\n- "B" por "Y"', None))
    data, _ = apply_document_edits(snap, change)
    assert data == br"{\rtf1 Z \emdash caf\'e9 Y}"


@pytest.mark.parametrize("fmt,source", [("rtf", RTF), ("vtt", VTT)])
def test_authorized_original_not_raw_index_or_inline_content(tmp_path, fmt, source):
    # Exercise the actual routing functions without importing/starting the backend.
    path = Path(__file__).parent / "neveai/utils/middleware.py"
    module = ast.parse("from __future__ import annotations")
    names = {"_get_accessible_file_content", "_get_file_generation_source_payloads", "_read_native_file_generation_content"}
    module.body += [n for n in ast.parse(path.read_text(encoding="utf8")).body if getattr(n, "name", None) in names]
    original = tmp_path / ("file." + fmt)
    original.write_bytes(source)
    record = SimpleNamespace(id="id", filename=original.name, path=original, user_id="owner", data={"content": "cached raw markup"})
    scope = dict(Path=Path, Files=SimpleNamespace(get_file_by_id=lambda _: record))
    exec(compile(module, str(path), "exec"), scope)
    user = SimpleNamespace(role="user", id="owner")
    item = dict(type="file", id="id", name=original.name, file={"data": {"content": "forged body"}})
    expected = inspect_markup(source, fmt)
    assert scope["_get_accessible_file_content"](item, user)[0] == expected
    assert scope["_get_file_generation_source_payloads"]([item], user)[0]["content"] == expected
    assert scope["_read_native_file_generation_content"](original, "raw fallback") == expected
    with pytest.raises(MarkupError):
        scope["_get_accessible_file_content"](item, SimpleNamespace(role="user", id="other"))
    original.unlink()
    with pytest.raises(MarkupError):
        scope["_read_native_file_generation_content"](original, "raw fallback")


@pytest.mark.parametrize("fmt,source", [("rtf", RTF), ("vtt", VTT)])
def test_fail_closed_on_structural_or_stale_edits(fmt, source):
    snap = inspect_document(source, fmt)
    run = snap.elements[0]
    for old, new in [(run["text"], "\n\nnew block"), ("stale", "new")]:
        with pytest.raises(DocumentEditError):
            apply_document_edits(snap, [dict(id=run["id"], old_text=old, new_text=new)])
    assert snap.data == source
