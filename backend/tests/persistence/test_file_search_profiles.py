import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from neveai.retrieval import document_encoder as encoder
from neveai.retrieval.file_search import search_file


@pytest.fixture
def backend(tmp_path, monkeypatch):
    # This suite intentionally disables migrations; config reads its table on first import.
    from neveai.internal.db import engine
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE IF NOT EXISTS config "
                                   "(id INTEGER PRIMARY KEY, data JSON, version INTEGER, "
                                   "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME)")
    monkeypatch.setenv("STATIC_DIR", str(tmp_path / "static"))
    import chromadb
    from neveai.retrieval.vector.dbs.chroma import ChromaClient
    db = ChromaClient.__new__(ChromaClient)
    db.client = chromadb.EphemeralClient()
    names = []
    def index(profile=None, texts=None):
        name = "file-" + str(uuid4())
        texts = texts or ["A NF-00417 vence em abril.", "A NF-00418 vence em maio.", "O contrato trata de licenças."]
        db.insert(name, [{"id": str(i), "text": t, "metadata": {"page": i},
                          "vector": [0., 1.] if i == 0 else [1., 0.]} for i, t in enumerate(texts)],
                  index_profile=profile)
        names.append(name)
        return name
    yield db, index
    for name in names:
        db.delete_collection(name)


def test_real_chroma_ids_pages_and_no_reencoding(backend):
    db, index = backend
    name = index()
    model = AsyncMock(return_value=[[0., 1.]])
    cache = {}
    async def find():
        for coll in [name, index()]:
            result = await search_file(db, coll, ["Quando vence a nf-00417?"], model, 2,
                                       lexical_weight=.5, query_vectors=cache)
            assert result["ids"][0][0] == "0"
            assert result["metadatas"][0][0] == {"page": 0}
    asyncio.run(find())
    model.assert_awaited_once()
    assert model.call_args.args == (["Quando vence a nf-00417?"],)


def test_encoder_identity_survives_reopen_and_rejects_mixed_writes(backend, monkeypatch):
    db, index = backend
    name = index(encoder.PROFILE)
    e5 = AsyncMock(return_value=[[0., 1.]])
    monkeypatch.setattr(encoder, "encode", e5)
    legacy = AsyncMock(side_effect=AssertionError("wrong embedding space"))
    query = ["Que nota vence em abril?"]
    result = asyncio.run(search_file(db, name, query, legacy, 1, lexical_weight=0))
    assert result["ids"] == [["0"]]
    legacy.assert_not_called()
    e5.assert_awaited_once_with(query, query=True)
    with pytest.raises(ValueError, match="outro modelo"):
        db.insert(name, [{"id": "x", "vector": [1., 0.], "text": "x", "metadata": {"page": 3}}])
    assert db.client.get_collection(name).count() == 3


def test_missing_encoder_falls_back_to_text_not_another_model(backend, monkeypatch):
    db, index = backend
    name = index(encoder.PROFILE)
    monkeypatch.setattr(encoder, "encode", AsyncMock(side_effect=RuntimeError("offline")))
    legacy = AsyncMock()
    result = asyncio.run(search_file(db, name, ["licencas"], legacy, 2, lexical_weight=.5))
    assert result["ids"] == [["2"]]
    legacy.assert_not_called()


def test_operator_can_select_dense_only_and_punctuation_does_not_break_search(backend):
    db, index = backend
    name = index(texts=["+-{}", "---!!"])
    dense = AsyncMock(return_value=[[0., 1.]])
    assert asyncio.run(search_file(db, name, ["XYZ"], dense, 1, lexical_weight=0))["ids"] == [["0"]]
    assert asyncio.run(search_file(db, name, ["XYZ"], dense, 1, lexical_weight=.5))["ids"] == [["0"]]


def test_only_rare_literal_references_adjust_automatic_weight():
    import math
    from neveai.retrieval.bm25_cache import document_terms
    from neveai.retrieval.file_search import _auto_weight
    assert document_terms("R$ 1.234,50, outro, NF-401") == ["r", "1.234,50", "outro", "nf-401"]
    index = NS(corpus_size=64, idf={"ab-771": math.log(65/1.5), "2026": math.log(65/40.5),
                                     "contrato": 3.8, "2": 3.8})
    assert _auto_weight(["ab-771", "contrato"], index, .5) > .5
    assert _auto_weight(["2", "2026", "contrato"], index, .5) == .5


def test_large_collection_never_bulk_reads_to_build_bm25(monkeypatch):
    from neveai.retrieval import file_search
    collection = Mock()
    collection.get.return_value = {"ids": []}
    assert file_search._bounded_corpus(collection, 100_000, ["o que determina o contrato?"], True) is None
    collection.get.assert_not_called()
    assert file_search._bounded_corpus(collection, 100_000, ["procure NF-00417"], True) is None
    assert collection.get.call_args.kwargs["limit"] <= 64
    assert "where_document" in collection.get.call_args.kwargs


def test_resource_limits_and_custom_optout_do_not_download(monkeypatch):
    cached = Mock(return_value=["weights", "tokenizer"])
    monkeypatch.setattr(encoder, "_cached", cached)
    monkeypatch.setattr(encoder, "_cpu_supported", lambda: True)
    monkeypatch.setenv("NEVE_RAG_DOCUMENT_MODEL", "auto")
    monkeypatch.setattr(encoder.psutil, "virtual_memory", lambda: NS(total=8 * 1024**3, available=2 * 1024**3))
    assert encoder.profile_for_new_index(30000) is None
    cached.assert_not_called()
    monkeypatch.setattr(encoder.psutil, "virtual_memory", lambda: NS(total=16 * 1024**3, available=5 * 1024**3))
    assert encoder.profile_for_new_index(30000) == encoder.PROFILE
    assert encoder.profile_for_new_index(6000) is None
    monkeypatch.setenv("NEVE_RAG_DOCUMENT_MODEL", "off")
    assert encoder.profile_for_new_index(30000) is None
    monkeypatch.setenv("NEVE_RAG_DOCUMENT_MODEL", "e5")
    monkeypatch.setattr(encoder, "_cpu_supported", lambda: False)
    assert encoder.profile_for_new_index(30000) is None


def test_pdf_page_pointers_fail_safe_with_old_or_edited_extraction():
    from neveai.retrieval.pdf_pages import PAGE_MAP, page_map, source_pages
    docs = [NS(page_content=t, metadata={"page": n, "partial_pages": "2"})
            for n, t in enumerate((" Cabeçalho", "", "Valor: R$ 70 "))]
    pointers = page_map(docs)
    flat = " ".join(d.page_content for d in docs)
    texts, tags = source_pages([flat], pointers)
    assert texts == [" Cabeçalho", "Valor: R$ 70 "]
    assert tags == [{"page": 0, "partial_pages": "2"}, {"page": 2, "partial_pages": "2"}]
    for invalid in ([flat + "x"], ["chunk 1", "chunk 2"], [flat.replace("  ", "xx")]):
        assert source_pages(invalid, pointers)[0] == invalid
    assert PAGE_MAP not in source_pages(["original"], pointers)[1][0]
    assert source_pages(["old full document"], {}) == (["old full document"], [{}])
