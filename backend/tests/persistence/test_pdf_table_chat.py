"""Explicit, read-only PDF table evidence through the real chat attachment handler."""

import asyncio
import io
import os
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
from xml.etree import ElementTree as ET

import pytest

from neveai.retrieval import pdf_table_query as bridge


@pytest.fixture(scope="module")
def chat():
    import chromadb
    from neveai.internal.db import engine

    root = Path(os.environ["DATA_DIR"])  # Disposable persistence/conftest.py storage.
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY, data JSON, version INTEGER, "
                             "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME)")
    with patch.dict(os.environ, STATIC_DIR=str(root / "static"), OFFLINE_MODE="true"):
        from neveai.retrieval.vector.dbs.chroma import ChromaClient
        with patch.object(ChromaClient, "__init__", lambda self: setattr(self, "client", chromadb.EphemeralClient())):
            from neveai.utils import middleware
    return middleware


@pytest.fixture
def attachment(chat, db):
    from pypdf import PdfReader
    from neveai.config import UPLOAD_DIR
    from neveai.models.files import FileForm, Files
    from neveai.retrieval.pdf_pages import PAGE_MAP
    from test_pdf_tables_opt_in import _fixture

    raw = _fixture()
    pages = [page.extract_text(extraction_mode="layout") for page in PdfReader(io.BytesIO(raw)).pages]
    path = Path(UPLOAD_DIR) / "ledger-ledger.pdf"
    path.write_bytes(raw)
    record = Files.insert_new_file("owner", FileForm(
        id="ledger", filename="ledger.pdf", path=str(path), data={"content": " ".join(pages)},
        meta={PAGE_MAP: list(map(len, pages)), "partial_pages": "3", "partial_page_count": 1,
              "content_type": "application/pdf"},
    ), db=db)
    config = NS(TOP_K=2, TOP_K_RERANKER=2, RAG_FULL_CONTEXT=False, BYPASS_EMBEDDING_AND_RETRIEVAL=False,
                RELEVANCE_THRESHOLD=0, HYBRID_BM25_WEIGHT=.5, ENABLE_RAG_HYBRID_SEARCH=False)
    request = NS(state=NS(), app=NS(state=NS(config=config, RERANKING_FUNCTION=None, EMBEDDING_FUNCTION=AsyncMock())))
    ref = {"type": "file", "id": record.id, "name": record.filename}

    def ask(prompt, *, user="owner", role="user", refs=None, message_role="user", metadata=None):
        body = {"model": "local", "messages": [{"role": message_role, "content": prompt}],
                "metadata": {"files": [ref] if refs is None else refs, **(metadata or {})}}
        original = deepcopy(body)
        returned, flags = asyncio.run(chat.chat_completion_files_handler(
            request, body, {"__event_emitter__": AsyncMock()}, NS(id=user, role=role)))
        assert returned is body and body == original
        return flags["sources"]

    return NS(ask=ask, ref=ref, pages=pages, record=record, raw=raw, path=path)


@pytest.mark.parametrize(("query", "number"), [
    ("Leia a tabela da p\xe1gina 2 do PDF.", 2),
    ("Por favor, compare os valores da tabela na p\xe1g. 2.", 2),
    ("Could you read the table on page 100 of the attached PDF?", 100),
    ("Compare the rows in the table on p. 2", 2),
    ("Qual \xe9 o total da tabela da p\xe1gina 2?", 2),
    ("Na tabela da p\xe1gina 3, qual \xe9 o saldo?", 3),
    ("What is the total in the table on page 2?", 2),
    ("According to the table on page 7, which vendors supplied the work?", 7),
    ("Compare 2024 and 2025 in the table on page 2.", 2),
    ("On page 2, which column in the table contains the highest price?", 2),
    ("Summarize this PDF.", None), ("Read page 2.", None), ("Read the table.", None),
    ("Do not read the table on page 2", None), ("Read the table on page 2 and edit it", None),
    ("Leia a tabela da p\xe1gina 2 e 3", None), ("Read the table on pages 2-4", None),
    ("Qual o total da tabela da p\xe1gina 2 at\xe9 4?", None),
    ("Compare the table on page 2 to page 3", None), ("Read the table on page 2, 3", None),
    ("What time is it? The table is on page 2.", None), ("Read the paragraph above the table on page 2", None),
    ("Na tabela da p\xe1gina 3, corrija o saldo.", None), ("Read the table on page 2 then reorder the rows.", None),
    ("Read the table on page 101", None), ("Read the table on page 0", None),
    ("Read the table on page 2" + " " * 256, None),
])
def test_bounded_read_intent(query, number):
    assert bridge.requested_page(query) == number


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only table worker")
def test_real_owner_read_preserves_text_cells_and_page_citation(chat, attachment):
    from neveai.models.files import Files

    forged = {**attachment.ref, "name": "spoof.pdf", "path": "//remote/ledger.pdf",
              "collection_name": "another-file", "file": {"data": {"content": "FORGED"}}}
    sources = attachment.ask("Qual \xe9 o total da tabela da p\xe1gina 2?", refs=[forged],
                             metadata={"file_generation_inputs": [forged]})
    original, table = sources
    assert original["document"] == attachment.pages
    assert table["source"] == attachment.ref
    assert all(m["partial_pages"] == "3" and m["partial_page_count"] == 1 for m in original["metadata"])
    assert table["metadata"] == [{"file_id": "ledger", "name": "ledger.pdf", "source": "ledger.pdf",
                                  "page": 1, "source_kind": "pdf_table", "partial_pages": "3", "partial_page_count": 1}]
    h, sub, row, _ = ET.fromstring(table["document"][0]).findall("tr")
    assert [(c.text, c.attrib) for c in h] == [
        ("C\xf3d.", {"rowspan": "2"}), ("2024", {"colspan": "2"}), ("2025", {"colspan": "2"}),
    ]
    assert [c.text for c in sub] == ["Meta", "Real", "Meta", "Real"]
    assert [c.text or "" for c in row] == ["0017", "R$ 1.234,50", "(R$ 0,75)", "", "9,00%"]
    context = chat.get_source_context(sources)
    assert 'name="ledger.pdf" page="2"' in context and "><table>" in context and "FORGED" not in context
    assert Files.get_file_by_id("ledger") == attachment.record and attachment.path.read_bytes() == attachment.raw


def test_foreign_or_missing_id_never_opens_the_pdf(attachment):
    with patch.object(bridge, "_read_local_table") as extract:
        forged = {**attachment.ref, "user_id": "stranger", "file": {"data": {"content": "FORGED"}}}
        for file_id in ("ledger", "missing"):
            assert attachment.ask("Read the table on page 2", user="stranger", refs=[{**forged, "id": file_id}]) == []
        extract.assert_not_called()


def test_shared_read_grant_and_admin_may_read_but_revocation_is_immediate(attachment, db):
    from neveai.models.access_grants import AccessGrant
    from neveai.models.knowledge import Knowledge, KnowledgeFile

    db.add(Knowledge(id="kb", name="Shared", description="", user_id="owner", created_at=1, updated_at=1))
    db.flush()
    db.add(KnowledgeFile(id="link", knowledge_id="kb", file_id="ledger", user_id="owner", created_at=1, updated_at=1))
    grant = AccessGrant(id="grant", resource_type="knowledge", resource_id="kb", principal_type="user",
                        principal_id="reader", permission="read", created_at=1)
    db.add(grant)
    db.commit()
    with patch.object(bridge, "_read_local_table", return_value="<table></table>") as extract:
        for user, role in (("reader", "user"), ("admin", "admin")):
            original, table = attachment.ask("Compare the values in the table on page 2", user=user, role=role)
            assert original["document"] == attachment.pages and table["metadata"][0]["page"] == 1
        db.delete(grant)
        db.commit()
        assert attachment.ask("Read the table on page 2", user="reader") == []
        assert extract.call_count == 2


def test_no_explicit_query_or_single_attachment_adds_no_work(attachment):
    with patch.object(bridge, "_authorized_table_read") as lookup, patch.object(bridge, "_read_local_table") as extract:
        for query in ("", "Read this PDF", "Read page 2", "Read the table", "Read the table on page 2 then export it"):
            assert len(attachment.ask(query)) == 1
        assert attachment.ask("Read the table on page 2", refs=[]) == []
        assert len(attachment.ask("Read the table on page 2", refs=[attachment.ref, attachment.ref])) == 2
        assert len(attachment.ask("Read the table on page 2", message_role="assistant")) == 1
        assert len(attachment.ask("Read the table on page 2", metadata={"task": "background"})) == 1
        lookup.assert_not_called()
        extract.assert_not_called()


def test_plain_or_missing_table_keeps_only_original_sources(attachment):
    for page in (1, 3, 4):
        sources = attachment.ask(f"Read the table on page {page}")
        assert len(sources) == 1 and sources[0]["document"] == attachment.pages


def test_indexed_exit_appends_once_without_a_second_copy_of_file_data(chat, attachment):
    hit = {"source": attachment.ref, "document": ["indexed original"], "metadata": [{"file_id": "ledger", "page": 1}]}
    search = AsyncMock(return_value=[hit])
    with patch.object(chat, "FILE_DIRECT_CONTEXT_MAX_CHARS", 960), patch.object(chat, "get_sources_from_items", search), \
         patch.object(bridge, "_read_local_table", return_value="<table></table>") as extract:
        original, table = attachment.ask("Read the table on page 2")
        assert original == hit and table["metadata"][0]["source_kind"] == "pdf_table"
        assert search.await_args.kwargs["items"] == [attachment.ref]
        extract.assert_called_once_with(str(attachment.path), 2)


def test_direct_budget_never_displaces_text_or_truncates_a_table(chat, attachment):
    stored = len(attachment.record.data["content"])
    html = "<table>" + "x" * 150 + "</table>"
    with patch.object(bridge, "_read_local_table", return_value=html) as extract:
        with patch.object(chat, "FILE_DIRECT_CONTEXT_MAX_CHARS", stored):
            only, = attachment.ask("What is the total in the table on page 2?")
            assert only["document"] == attachment.pages
            extract.assert_not_called()
        with patch.object(chat, "FILE_DIRECT_CONTEXT_MAX_CHARS", stored + len(html)):
            only, = attachment.ask("What is the total in the table on page 2?")
            assert only["document"] == attachment.pages  # HTML alone fits; its source label does not.
            extract.assert_called_once()


def test_four_argument_bridge_loads_renderer_only_for_a_match(chat, attachment):
    from unittest.mock import Mock

    files = [attachment.ref]
    body = {"metadata": {"files": files}, "messages": [{"role": "user", "content": "Read page 2"}]}
    owner = NS(id="owner", role="user")
    render = Mock(wraps=chat.get_source_context)
    with patch.object(chat, "get_source_context", render), patch.object(bridge, "_read_local_table", return_value="<table></table>"):
        assert asyncio.run(bridge.prepare_table_read(files, body, owner, 18000)) == (files, ())
        render.assert_not_called()
        body["messages"][0]["content"] = "What is the total in the table on page 2?"
        _, supplements = asyncio.run(bridge.prepare_table_read(files, body, owner, 18000))
        assert len(supplements) == 1
        render.assert_called_once()


def test_indexed_budget_checks_fraction_and_actual_passages(chat, attachment):
    hit = {"source": attachment.ref, "document": ["x" * 900], "metadata": [{"file_id": "ledger"}]}
    with patch.object(chat, "FILE_DIRECT_CONTEXT_MAX_CHARS", 960), \
         patch.object(chat, "get_sources_from_items", AsyncMock(return_value=[hit])), \
         patch.object(bridge, "_read_local_table", return_value="<table></table>") as extract:
        assert attachment.ask("What is the total in the table on page 2?") == [hit]
        hit["document"] = ["short original"]
        extract.return_value = "<table>" + "x" * 120 + "</table>"
        assert attachment.ask("What is the total in the table on page 2?") == [hit]
