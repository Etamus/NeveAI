import asyncio
from copy import deepcopy
import hashlib
import io
import json
from importlib import metadata
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from docx import Document
from lxml import etree
import pytest

from neveai.utils import officeagent as agent
from neveai.utils.document_edits import (
    DocumentEditError,
    _office_parts,
    _xml,
    inspect_document,
)


def example():
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "Header stays"
    doc.add_paragraph("Untouched body")
    doc.add_paragraph().add_run("One draft copy.").bold = True
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "Table stays"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def require_wheel():
    try:
        installed = metadata.version("officeagent-mcp")
    except metadata.PackageNotFoundError:
        pytest.skip("optional OfficeAgent wheel not installed")
    assert installed == agent.VERSION


def test_explicit_request_only():
    assert agent.tracked_request(
        "Substitua “rascunho” por “final” com controle de alterações."
    ) == ["rascunho", "final"]
    assert agent.tracked_request(
        'Using Track Changes, replace "Draft" with "Ready".'
    ) == ["Draft", "Ready"]
    assert agent.tracked_request('Replace "track changes" with "audit".') is None
    assert agent.tracked_request("Explain tracked changes.") is None
    assert agent.tracked_request("Explain how to use tracked changes.") is None
    assert (
        agent.tracked_request('Replace "a" with "b" without using track changes')
        is None
    )
    for bad in (
        "Revise everything using track changes",
        'Replace "a" with "a" using track changes',
        'Replace "a" with "" using track changes',
    ):
        with pytest.raises(DocumentEditError):
            agent.tracked_request(bad)


def test_reject_unverified_scope(monkeypatch):
    def unexpected():
        pytest.fail("An unsupported input reached the SDK")

    monkeypatch.setattr(agent, "_binary", unexpected)
    snap = inspect_document(example(), "docx")
    for old in ["missing", "Header", "Table", "t"]:
        with pytest.raises(DocumentEditError):
            agent.apply_tracked_replacement(snap, [old, "Updated"])
    with pytest.raises(DocumentEditError):
        agent.apply_tracked_replacement(
            inspect_document(b"draft", "txt"), ["draft", "done"]
        )


def test_missing_wheel_is_actionable(monkeypatch):
    def missing(_):
        raise metadata.PackageNotFoundError()

    monkeypatch.setattr(metadata, "version", missing)
    with pytest.raises(DocumentEditError, match="officeagent-mcp==1.3.2"):
        agent.apply_tracked_replacement(
            inspect_document(example(), "docx"), ["draft", "ready"]
        )


def test_word_session_ids_and_split_styled_text_survive_review():
    require_wheel()
    doc = Document()
    p = doc.add_paragraph()
    for s, bold in [("Pay in 1", True), ("5 days please.", False)]:
        r = p.add_run(s)
        r.bold = bold
        for key in ("rsidR", "rsidDel", "rsidRPr"):
            r._r.set(agent.NS + key, "00AB0123")
    buf = io.BytesIO()
    doc.save(buf)
    data, report = agent.apply_tracked_replacement(inspect_document(buf.getvalue(), "docx"), ["15 days", "one month"])
    assert report["changed_parts"] == [agent.MAIN]
    root = _xml(_office_parts(data)[agent.MAIN])
    p = next(root.iter(agent.NS + "p"))
    for ignored, expected in [("del", "Pay in one month please."), ("ins", "Pay in 15 days please.")]:
        assert "".join("".join(n.itertext()) for n in p if n.tag != agent.NS + ignored) == expected
    assert all(r.get(agent.NS + "rsidR") == "00AB0123" for r in p.iter(agent.NS + "r"))


def test_commit_without_revisions_is_not_success(monkeypatch):
    roots = []

    async def false_commit(_, root, old, new):
        roots.append(root)
        digest = hashlib.sha256((root / "work/source.docx").read_bytes()).hexdigest()
        return {
            "committed": True,
            "isValid": True,
            "errors": [],
            "outputName": "source.docx",
            "receipt": {"inputSha256": digest, "outputSha256": digest},
        }

    monkeypatch.setattr(agent, "_binary", lambda: "stub")
    monkeypatch.setattr(agent, "_call", false_commit)
    with pytest.raises(DocumentEditError, match="nao confirmou"):
        agent.apply_tracked_replacement(
            inspect_document(example(), "docx"), ["draft", "ready"]
        )
    assert roots and not roots[0].exists()


@pytest.mark.parametrize("fault", ["text", "style", "untracked", "duplicate_id"])
def test_revision_markup_must_match(fault):
    p = _xml(f'<w:p xmlns:w="{agent.W}"><w:r><w:t>draft</w:t></w:r></w:p>'.encode())
    original = p[0]
    p.remove(original)
    for kind, text_tag, text, rid in (
        ("del", "delText", "draft", "1"),
        ("ins", "t", "ready", "2"),
    ):
        wrapper = etree.SubElement(p, agent.NS + kind)
        for key, value in {
            "id": rid,
            "author": "OfficeAgent",
            "date": "2026-11-26T09:00:00Z",
        }.items():
            wrapper.set(agent.NS + key, value)
        run = etree.SubElement(wrapper, agent.NS + "r")
        etree.SubElement(run, agent.NS + text_tag).text = text
    assert agent._verified_runs(p, original, "draft", "draft", "ready")[1] == {"1", "2"}
    if fault == "text":
        p[1][0][0].text = "unrequested"
    elif fault == "style":
        p[1][0].insert(0, etree.Element(agent.NS + "rPr"))
    elif fault == "untracked":
        p.append(deepcopy(original))
    else:
        p[1].set(agent.NS + "id", "1")
    with pytest.raises(DocumentEditError):
        agent._verified_runs(p, original, "draft", "draft", "ready")


def test_ferramentas_real_revision_and_direct_edit(tmp_path):
    require_wheel()
    # Backend imports initialize storage. Never inherit the live database or
    # another suite's engine/migration settings.
    subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), str(tmp_path)],
        env={**os.environ, "DATA_DIR": str(tmp_path), "OFFLINE_MODE": "true",
             "DATABASE_URL": f"sqlite:///{tmp_path.as_posix()}/test.db",
             "ENABLE_DB_MIGRATIONS": "true"},
        check=True, timeout=90,
    )


def _exercise_download(tmp_path, monkeypatch):
    from neveai.models.files import Files
    from neveai.routers import files
    from neveai.tools import builtin
    from neveai.utils import middleware

    doc = Document(io.BytesIO(example()))
    # Some producers serialize cell margins as decimals. This unrelated
    # pre-existing schema diagnostic must not block a verified body-text edit.
    margin = doc.styles.element.xpath(".//w:tblCellMar/w:left")[0]
    margin.set(agent.NS + "w", "100.0")
    source_bytes = io.BytesIO()
    doc.save(source_bytes)
    original = source_bytes.getvalue()
    path = tmp_path / "stored-original"
    path.write_bytes(original)
    source = SimpleNamespace(
        id="doc", filename="contract.docx", path=str(path), user_id="owner", data={}
    )
    attachments = [{"id": source.id, "name": source.filename, "type": "file"}]
    user = {
        "id": "owner",
        "name": "Tester",
        "role": "user",
        "email": "test@example.com",
        "created_at": 0,
        "updated_at": 0,
        "last_active_at": 0,
    }
    uploads = []

    def capture(**kwargs):
        uploads.append((kwargs["file"].file.read(), kwargs["metadata"]))
        return SimpleNamespace(id="result", meta={})

    monkeypatch.setattr(files, "upload_file_handler", capture)
    monkeypatch.setattr(Files, "get_file_by_id", lambda _: source)
    monkeypatch.setattr(
        middleware, "_get_file_generation_source_payloads", lambda docs, _, *, macro_metadata_only=False: docs
    )
    prompt = 'Replace "draft" with "final" using Track Changes.'

    def plan(prompt, docs=attachments):
        return asyncio.run(
            middleware._plan_attachment_file_generation(
                None, {}, None, {}, prompt, docs, True
            )
        )

    tracked = plan(prompt)
    from neveai.utils.document_edit_planner import propose_document_edits
    insert = """Coloque "extra" no texto do arquivo, depois de 'draft" """
    for instruction in (prompt, insert):
        assert asyncio.run(middleware._route_document_turn(None, {}, None, {}, instruction, attachments)) == "use_file"
    assert plan(insert)["edit_mode"] == "patch"
    assert (tracked["operation"], tracked["edit_mode"], tracked["output_format"]) == (
        "edit",
        "patch",
        "docx",
    )
    assert "tracked_replacement" not in plan('Replace "draft" with "final".')
    for docs in ([], attachments * 2, [{"name": "table.xlsx"}]):
        with pytest.raises(ValueError, match="DOCX"):
            plan(prompt, docs)

    def publish(prompt, changes, digest):
        return json.loads(
            asyncio.run(
                builtin.create_downloadable_file(
                    "review.docx",
                    "",
                    "docx",
                    source.id,
                    json.dumps(changes),
                    digest,
                    __request__=object(),
                    __user__=user,
                    __chat_id__="chat",
                    __message_id__="turn",
                    __metadata__={"files": attachments, "user_prompt": prompt},
                )
            )
        )

    digest = hashlib.sha256(original).hexdigest()
    changes = {"tracked_replacement": tracked["tracked_replacement"]}
    assert "error" in publish(prompt, changes, "stale")
    assert "error" in publish(prompt, [], digest)
    assert "error" in publish(
        prompt, {"tracked_replacement": ["draft", "other"]}, digest
    )
    assert "error" in publish('Replace "draft" with "final".', changes, digest)
    assert not uploads
    response = publish(prompt, changes, digest)
    assert response.get("status") == "success", response
    out, report = uploads.pop()
    assert report["generation_engine"] == "officeagent"
    assert "no_new_office_schema_errors" in report["document_validation"]["checks"]
    assert report["document_edit"]["output_sha256"] == hashlib.sha256(out).hexdigest()
    before, after = _office_parts(original), _office_parts(out)
    assert before.keys() == after.keys()
    assert {name for name in before if before[name] != after[name]} == {agent.MAIN}
    ns = {"w": agent.W}
    root = _xml(after[agent.MAIN])
    assert root.xpath("//w:del/w:r/w:delText/text()", namespaces=ns) == ["draft"]
    assert root.xpath("//w:ins/w:r/w:t/text()", namespaces=ns) == ["final"]
    p = root.xpath("//w:del/..", namespaces=ns)[0]
    assert p.xpath("./w:r/w:t/text()", namespaces=ns) == ["One ", " copy."]
    assert len(p.xpath(".//w:rPr/w:b", namespaces=ns)) == 4
    # Undo the verified run sequence: every other body node/attribute is identical.
    original_root = _xml(before[agent.MAIN])
    original_p = original_root.xpath("//w:p[w:r/w:t='One draft copy.']", namespaces=ns)[
        0
    ]
    p[:] = [deepcopy(child) for child in original_p]
    assert etree.tostring(root, method="c14n") == etree.tostring(
        original_root, method="c14n"
    )
    assert path.read_bytes() == original

    direct = [
        {
            "id": "word/document.xml:p1",
            "old_text": "One draft copy.",
            "new_text": "One final copy.",
        }
    ]
    assert (
        publish('Replace "draft" with "final".', direct, digest)["status"] == "success"
    )
    assert uploads[0][1]["generation_engine"] == "preserving_edit"
    assert not _xml(_office_parts(uploads[0][0])[agent.MAIN]).xpath(
        "//w:ins|//w:del", namespaces=ns
    )
    changes = asyncio.run(propose_document_edits(inspect_document(original, "docx"), insert, None))
    assert publish(insert, changes, digest)["status"] == "success"
    assert Document(io.BytesIO(uploads[-1][0])).paragraphs[1].text == "One draft extra copy."


if __name__ == "__main__":
    with pytest.MonkeyPatch.context() as patch:
        _exercise_download(Path(sys.argv[1]), patch)
