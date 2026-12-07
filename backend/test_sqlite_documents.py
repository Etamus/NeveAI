"""Offline Arquivos tests: no application startup, live index, model or API."""

import ast
import asyncio
import hashlib
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from neveai.utils.document_edit_planner import propose_document_edits
from neveai.utils.document_edits import DocumentEditError, apply_document_edits, inspect_document, inspect_document_path
from neveai.utils.generated_files import GeneratedFileError, MIME_TYPES, build_generated_file
from neveai.utils.sqlite_documents import MAX_BYTES, MAX_TEXT, read_sqlite_context


def fixture(extra=None):
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE inventario(id INTEGER PRIMARY KEY, valor TEXT)")
        db.execute("INSERT INTO inventario VALUES(23,'K123 G456')")
        db.execute('CREATE TABLE "other"(n INTEGER, b BLOB, optional TEXT, txt TEXT NOT NULL)')
        db.execute("INSERT INTO other VALUES(9,?,?,?)", (b"hidden blob", None, "keep"))
        if extra:
            db.execute(extra)
        db.commit()
        return db.serialize()


@pytest.mark.parametrize("fmt", ["db", "sqlite", "sqlite3"])
def test_read_plan_patch_and_preserve(tmp_path, fmt, monkeypatch):
    path = tmp_path / f"matrix.{fmt}"
    raw = fixture()
    path.write_bytes(raw)
    connections = []
    real_connect = sqlite3.connect

    def connect(uri, /, **kwargs):
        assert uri.endswith(("/document.db?mode=ro", "/document.db?mode=rw"))
        assert path.as_uri() not in uri and tmp_path.as_uri() not in uri
        connections.append(uri)
        return real_connect(uri, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect)
    content = read_sqlite_context(path, fmt)
    assert "K123 G456" in content and "hidden blob" not in content
    snap = inspect_document_path(path, fmt)
    assert snap.inventory["rows"] == 2 and snap.inventory["cells"] == 6
    assert [e["column"] for e in snap.elements if e["editable"]] == ["valor", "txt"]
    edits = asyncio.run(propose_document_edits(snap, 'Substitua "K123" por "N789".', None))
    # SQL-looking strings are inert bound values.
    edits[0]["new_text"] += "'; DELETE FROM other; --"
    out, receipt = apply_document_edits(snap, edits)
    assert path.read_bytes() == raw == snap.data
    assert len(list(tmp_path.iterdir())) == 1
    assert receipt["validation"] == "passed" and receipt["changed_elements"] == 1
    assert receipt["source_sha256"] == hashlib.sha256(raw).hexdigest()
    assert receipt["output_sha256"] == hashlib.sha256(out).hexdigest()
    with closing(real_connect(":memory:")) as db:
        db.deserialize(out)
        assert db.execute("SELECT * FROM inventario").fetchall() == [(23, edits[0]["new_text"])]
        assert db.execute("SELECT * FROM other").fetchall() == [(9, b"hidden blob", None, "keep")]
    assert any(s.endswith("mode=rw") for s in connections)
    assert MIME_TYPES[fmt] == "application/vnd.sqlite3"
    with pytest.raises(GeneratedFileError):
        build_generated_file(path.name, "SELECT 1", fmt)


@pytest.mark.parametrize("ddl", [
    "CREATE TRIGGER audit AFTER UPDATE ON inventario BEGIN UPDATE other SET txt='changed'; END",
    "CREATE VIEW v AS SELECT * FROM inventario",
    "CREATE VIRTUAL TABLE f USING fts5(content)",
    "CREATE TABLE t(n TEXT CHECK(length(n)>0))",
    "CREATE TABLE t(n TEXT DEFAULT CURRENT_TIMESTAMP)",
    "CREATE TABLE t(n TEXT, p TEXT GENERATED ALWAYS AS (upper(n)))",
    "CREATE INDEX idx ON inventario(valor)",
    "CREATE TABLE t(id INTEGER REFERENCES inventario(id))",
    "CREATE TABLE t(rowid INTEGER, txt TEXT)",
    "CREATE TABLE t(n TEXT PRIMARY KEY) WITHOUT ROWID",
])
def test_reject_entire_schema_before_data_access(ddl, monkeypatch):
    raw = fixture(ddl)
    statements = []
    real_connect = sqlite3.connect

    def traced(*args, **kwargs):
        db = real_connect(*args, **kwargs)
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(sqlite3, "connect", traced)
    with pytest.raises(DocumentEditError):
        inspect_document(raw, "db")
    assert not any("_rowid_" in sql or "quick_check" in sql or sql.startswith("UPDATE") for sql in statements)


@pytest.mark.parametrize("changes", [
    {"id": "inventario:23:0"}, {"id": "other:1:2"}, {"id": "not-a-target"},
    {"old_text": "stale"}, {"value_type": "number"}, {"sql": "SELECT 1"},
    {"new_text": "x" * (MAX_TEXT + 1)}, {"id": ["bad"]},
])
def test_reject_invalid_changes(changes):
    snap = inspect_document(fixture(), "db")
    edit = {"id": "inventario:23:1", "old_text": "K123 G456", "new_text": "novo", **changes}
    with pytest.raises(DocumentEditError):
        apply_document_edits(snap, [edit])


def test_limits_and_atomic_failure(tmp_path):
    raw = fixture()
    for bad in (b"not SQLite", raw[:-1], raw[:18] + b"\x02\x02" + raw[20:], raw + bytes(MAX_BYTES)):
        with pytest.raises(DocumentEditError):
            inspect_document(bad, "db")
    for extra in ("INSERT INTO inventario(valor) VALUES('" + "z" * (MAX_TEXT + 1) + "')",
                  "WITH RECURSIVE r(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM r WHERE n<4096) "
                  "INSERT INTO inventario(valor) SELECT 'v' FROM r"):
        with pytest.raises(DocumentEditError):
            inspect_document(fixture(extra), "db")
    path = tmp_path / "original.db"
    path.write_bytes(raw)
    snap = inspect_document_path(path, "db")
    first = {"id": "inventario:23:1", "old_text": "K123 G456", "new_text": "new"}
    second = {"id": "other:1:3", "old_text": "keep", "new_text": "change", "sql": "ignored?"}
    for edits in ([first, first], [first] * 129, [first, second]):
        with pytest.raises(DocumentEditError):
            apply_document_edits(snap, edits)
    assert path.read_bytes() == snap.data == raw


def test_batch_targets_exact_rows_even_with_identical_values():
    raw = fixture("INSERT INTO inventario VALUES(24, 'K123 G456')")
    snap = inspect_document(raw, "db")
    out, receipt = apply_document_edits(snap, [
        {"id": "inventario:24:1", "old_text": "K123 G456", "new_text": "24"},
        {"id": "other:1:3", "old_text": "keep", "new_text": ""},
    ])
    assert receipt["changed_parts"] == ["inventario", "other"]
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(out)
        assert db.execute("SELECT id, valor FROM inventario ORDER BY id").fetchall() == [(23, "K123 G456"), (24, "24")]
        assert db.execute("SELECT txt, optional FROM other").fetchone() == ("", None)


def test_middleware_reads_authorized_copy_not_inline_or_index(tmp_path):
    from heapq import nlargest
    from unittest.mock import AsyncMock
    # Importing all of middleware initializes unrelated live services. Exercise
    # its actual functions with a private record, like test_document_read_scope.
    path = tmp_path / "opaque-storage-key"
    path.write_bytes(fixture())
    record = SimpleNamespace(id="src", filename="test.db", path=str(path), user_id="owner")
    item = {"type": "file", "id": "src", "name": "test.db", "file": {"data": {"content": "FORGED"}}}
    scope = dict(Files=SimpleNamespace(get_file_by_id=lambda _: record), Path=Path, re=re, asyncio=asyncio, nlargest=nlargest,
                 _clipboard_retrieval_sources=AsyncMock(side_effect=lambda req, files, msgs, user: (files, [], False)),
                 get_last_user_message=lambda msgs: "K123", FILE_RETRIEVAL_FALLBACK_CHUNK_CHARS=4000,
                 FILE_RETRIEVAL_FALLBACK_MAX_CHARS=12_000)
    names = {"_sqlite_record_payload", "_get_accessible_file_content", "_get_file_generation_source_payloads",
             "_build_file_fallback_sources", "_rank_file_passages", "_build_file_source", "_split_file_content", "chat_completion_files_handler"}
    source = Path(__file__).parent / "neveai/utils/middleware.py"
    module = ast.parse("from __future__ import annotations")
    module.body.extend(n for n in ast.parse(source.read_text(encoding="utf8")).body if getattr(n, "name", None) in names)
    exec(compile(module, str(source), "exec"), scope)
    owner = SimpleNamespace(role="user", id="owner")
    body = {"metadata": {"files": [item]}, "messages": []}

    def read():
        _, flags = asyncio.run(scope["chat_completion_files_handler"](
            SimpleNamespace(state=SimpleNamespace()), body, {"__event_emitter__": None}, owner))
        return flags["sources"][0]["document"][0]

    assert "K123 G456" in read() and "FORGED" not in read()
    payload = scope["_get_file_generation_source_payloads"]([item], owner)[0]
    assert "K123 G456" in payload["content"] and payload["id"] == "src"
    owner.id = "different"
    with pytest.raises(GeneratedFileError):
        read()
    owner.id = "owner"
    path.write_bytes(b"bad sqlite")
    with pytest.raises(DocumentEditError):
        read()
