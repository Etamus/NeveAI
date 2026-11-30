"""Offline only. No backend, download, Office COM or inference endpoints."""

import hashlib
import io
import json
from pathlib import Path

import olefile
import pytest

from neveai.utils import legacy_office as legacy
from neveai.utils.document_edits import DocumentEditError


FIXTURES = Path(__file__).resolve().parents[1] / "logs/files-matrix-20261129"
SOURCE = {
    "doc": ("simple.doc", "WordDocument", b"This is a simple file created with Word 97-SR2.",
            "4876e828e62d490fa188c7c4e47013e2e0dfdf02f5903dfd374bc0d2b2049ca1"),
    "xls": ("Simple.xls", "Workbook", b"replaceMe",
            "2b5ec8298bacffdca61c50f6f7607da0a4e63cf76fa011c62f203e6a66bc072a"),
    "ppt": ("basic_test_ppt_file.ppt", "PowerPoint Document", b"This is a test title",
            "e8fd4c38ad72ce3735acbca0b60dd5870fb60f819c169e3947d166f4f1bcc79d"),
}
private_engine = pytest.mark.skipif(not (legacy.PROGRAM / "soffice.bin").exists(), reason="optional private Office")


@pytest.mark.parametrize("prompt, expected", [
    ("Salve a c\u00f3pia como DOCX.", ""), ("Save as .docx", ""),
    ("Converta para DOCX e substitua \"a\" por \"b\".", 'substitua "a" por "b".'),
    ('Replace "June" with "July". Save the edited copy as DOCX.', 'Replace "June" with "July"'),
    ('Convert the file to DOCX; add "new" after "draft".', 'add "new" after "draft".'),
])
def test_consent(prompt, expected):
    assert legacy.conversion_instruction(prompt, "doc") == expected


@pytest.mark.parametrize("prompt", [
    'Replace "save as DOCX" with "draft".', 'Do not convert to DOCX.',
    'Do not save as DOCX', 'N\u00e3o salve a c\u00f3pia como DOCX.',
    'What happens if I save as DOCX?', 'Convert to XLSX',
    'Replace "a" with "b". Do not convert to DOCX.', '"Convert to DOCX"',
    'Convert to DOCX only if signed', 'Save as DOCX. Run the links.',
])
def test_no_implicit_authorization(prompt):
    with pytest.raises(DocumentEditError):
        legacy.conversion_instruction(prompt, "doc")


def test_derivative_is_not_conversion():
    src = [{"id": "one", "name": "archive.doc"}]
    assert legacy.legacy_plan("Extraia os nomes e devolva um arquivo TXT.", src, 1) is None
    assert legacy.legacy_plan("Save as DOCX", src, 1)["preserve_attachment_edit"]
    with pytest.raises(DocumentEditError):
        legacy.legacy_plan('Replace "a" with "b"', src, 1)
    with pytest.raises(DocumentEditError):
        legacy.legacy_plan("Save as DOCX", src, 2)


def test_nonpassive_biff_rejected_before_office(monkeypatch):
    data, row = actual("xls", 1)
    stream = io.BytesIO(data)
    with olefile.OleFileIO(stream, write_mode=True) as ole:
        raw = ole.openstream("Workbook").read()
        ole.write_stream("Workbook", b"\x06\x00" + raw[2:])  # FORMULA, not permitted in the verified profile
    data = stream.getvalue()
    monkeypatch.setattr(legacy, "_run", lambda *args: pytest.fail("opened non-passive BIFF"))
    with pytest.raises(DocumentEditError):
        legacy.verified_conversion(data, "xls", row["prompt"], hashlib.sha256(data).hexdigest())


def test_render_gate_detects_position_change_with_all_text_intact(tmp_path):
    import pymupdf
    from neveai.utils.legacy_office_fidelity import _compare_render
    for name, x in [("a", 30), ("b", 33)]:
        with pymupdf.open() as doc:
            doc.new_page().insert_text((x, 40), "Identical text")
            doc.save(tmp_path / name)
    with pytest.raises(DocumentEditError):
        _compare_render(tmp_path/"a", tmp_path/"b")


def actual(fmt, i):
    name, stream, original, digest = SOURCE[fmt]
    path = FIXTURES / "fixtures" / name
    if not path.is_file() or not (FIXTURES / "scenarios.json").is_file():
        pytest.skip("matrix evidence not present; no network fallback")
    data = path.read_bytes()
    assert hashlib.sha256(data).hexdigest() == digest
    row = next(s for s in json.loads((FIXTURES / "scenarios.json").read_bytes()) if s["id"] == f"{fmt}-{i:03}")
    buf = io.BytesIO(data)
    with olefile.OleFileIO(buf, write_mode=True) as ole:
        raw = ole.openstream(stream).read()
        ole.write_stream(stream, raw.replace(original, row["text"].encode().ljust(len(original))))
    return buf.getvalue(), row


@pytest.mark.parametrize("fmt", ["doc", "xls", "ppt"])
def test_upload_dispatch_does_not_call_system_office(fmt):
    from neveai.retrieval.loaders.main import Loader
    assert isinstance(Loader()._get_loader("sample."+fmt, "application/octet-stream", "opaque"), legacy.LegacyLoader)
    mime = {"doc": "application/msword", "xls": "application/vnd.ms-excel", "ppt": "application/vnd.ms-powerpoint"}
    assert Loader()._get_loader("opaque", mime[fmt], "opaque").fmt == fmt


@private_engine
@pytest.mark.parametrize("fmt", ["doc", "xls", "ppt"])
def test_real_binary_read(tmp_path, fmt):
    data, row = actual(fmt, 0)
    path = tmp_path / "opaque"
    path.write_bytes(data)
    sections = legacy.read_legacy(path, fmt)
    assert any(row["text"] in text for _, text in sections)
    if fmt == "ppt":
        assert sum(text.count(row["text"]) for _, text in sections) == 1
        assert any("These are the notes for page 1" in text for _, text in sections)
    assert path.read_bytes() == data


@private_engine
@pytest.mark.parametrize("fmt,i", [("doc", 1), ("xls", 3), ("doc", 6)])
def test_real_verified_edit(fmt, i):
    from neveai.utils.document_validation import validate_document_output
    data, row = actual(fmt, i)
    digest = hashlib.sha256(data).hexdigest()
    out, receipt, baseline = legacy.verified_conversion(data, fmt, row["prompt"], digest)
    assert receipt["source_sha256"] == digest and receipt["changed_elements"] == 1
    reopened = legacy.inspect_document(out, row["ext"])
    assert any(row["want"] in e["text"] for e in reopened.elements)
    assert reopened.inventory["images"] == baseline.inventory["images"] == 0
    if fmt == "xls":
        assert reopened.inventory["sheets"] == 3 and reopened.elements[0]["cell"] == "A1"
    assert validate_document_output(out, row["ext"], original_data=baseline.data)["validation"] == "passed"


@private_engine
def test_seeded_ppt_cannot_be_published_after_slide_rename(tmp_path):
    from neveai.utils.legacy_office_fidelity import compare_conversion
    from xml.etree import ElementTree
    from zipfile import ZipFile

    data, row = actual("ppt", 1)
    (tmp_path / "input.ppt").write_bytes(data)
    legacy._run(tmp_path, "ppt", "verify")
    def slide_name(file):
        with ZipFile(file) as archive:
            page = ElementTree.fromstring(archive.read("content.xml")).find(".//{*}page")
            return next(v for k, v in page.attrib.items() if k.endswith("}name"))
    assert slide_name(tmp_path / "before.odf") == "This is a test title"
    assert slide_name(tmp_path / "after.odf").strip() == row["text"]
    snap = legacy.inspect_document((tmp_path / "converted.pptx").read_bytes(), "pptx")
    with pytest.raises(DocumentEditError, match="alterou"):
        compare_conversion(tmp_path, "ppt", data, snap)


def test_missing_engine_and_stale_digest_do_not_rebuild(monkeypatch, tmp_path):
    data, row = actual("doc", 1)
    monkeypatch.setattr(legacy, "PROGRAM", tmp_path)
    with pytest.raises(DocumentEditError, match="mudou"):
        legacy.verified_conversion(data, "doc", row["prompt"], "stale")
    with pytest.raises(DocumentEditError, match="privado"):
        legacy.verified_conversion(data, "doc", row["prompt"], hashlib.sha256(data).hexdigest())


def test_final_slide_identity_cannot_follow_an_authorized_title_edit(tmp_path):
    from xml.etree import ElementTree as ET
    from zipfile import ZipFile
    from neveai.utils.legacy_office_fidelity import compare_edited_slides
    def slide(filename, name, title):
        body = ET.fromstring('<document><body><presentation><page><frame><text-box><p/>'
                             '</text-box></frame></page></presentation></body></document>')
        body.find(".//page").set("name", name)
        for key in ("x", "y", "width", "height"):
            body.find(".//frame").set(key, "2cm")
        body.find(".//p").text = title
        with ZipFile(tmp_path/filename, "w") as archive:
            archive.writestr("content.xml", ET.tostring(body))
        return tmp_path/filename
    changes = [{"old_text": "Previous heading", "new_text": "Updated heading"}]
    source = slide("source", "Section 17", "Previous heading")
    compare_edited_slides(source, slide("kept", "Section 17", "Updated heading"), changes)
    with pytest.raises(DocumentEditError):
        compare_edited_slides(source, slide("renamed", "Updated heading", "Updated heading"), changes)


@private_engine
def test_offline_editable_candidate_still_fails_full_gate():
    import runpy
    probe = runpy.run_path(str(FIXTURES.parents[1]/"scripts/probe_legacy_ppt_repair.py"))["probe"]
    data, row = actual("ppt", 1)
    report = probe(data)
    assert report["stored_names"] == report["source_names"]
    assert report["reopened_names"][0].strip() == row["text"]
    assert report["stored_names"] != report["reopened_names"]
    assert 1 < report["candidate_drift"][1]["max_pt"] < report["raw_drift"][1]["max_pt"]
    assert report["full_fidelity"] != "passed" and report["render"] != "passed"


def test_verify_rejects_unrelated_or_clipped_output(tmp_path):
    import pymupdf
    from neveai.utils.legacy_office_fidelity import compare_edited_pages
    for name, text in [("a", "Draft 123"), ("b", "Final 12")]:
        with pymupdf.open() as doc:
            doc.new_page().insert_text((10, 30), text)
            doc.save(tmp_path / name)
    with pytest.raises(DocumentEditError):
        compare_edited_pages(tmp_path/"a", tmp_path/"b", [{"old_text":"Draft", "new_text":"Final"}])
