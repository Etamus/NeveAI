"""Composer uploads, chat retrieval and explicit indexing against disposable storage."""

import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import BackgroundTasks, HTTPException, UploadFile
from starlette.datastructures import Headers


@pytest.fixture(scope="module")
def routes():
    import chromadb
    from neveai.internal.db import engine

    root = Path(os.environ["DATA_DIR"])  # owned by persistence/conftest.py
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY, data JSON, "
                                   "version INTEGER, created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME)")
    with patch.dict(os.environ, STATIC_DIR=str(root / "static"), OFFLINE_MODE="true"):
        from neveai.retrieval.vector.dbs.chroma import ChromaClient
        with patch.object(ChromaClient, "__init__", lambda self: setattr(self, "client", chromadb.EphemeralClient())):
            from neveai.routers import files, retrieval
            from neveai.utils import middleware
    return NS(files=files, retrieval=retrieval, chat=middleware)


@pytest.fixture
def app(routes, db):
    async def encode(texts, **kwargs):
        def vector(text):
            return [1., 0.] if "QUARTZO" in text else [0., 1.]
        return vector(texts) if isinstance(texts, str) else [vector(text) for text in texts]

    config = NS(ALLOWED_FILE_EXTENSIONS=[], STT_SUPPORTED_CONTENT_TYPES=[], TOP_K=1, TOP_K_RERANKER=1,
                BYPASS_EMBEDDING_AND_RETRIEVAL=False, RAG_FULL_CONTEXT=False, PDF_LOADER_MODE="page", PDF_EXTRACT_IMAGES=False,
                ENABLE_RAG_HYBRID_SEARCH=False, HYBRID_BM25_WEIGHT=.5, RELEVANCE_THRESHOLD=0.,
                ENABLE_MARKDOWN_HEADER_TEXT_SPLITTER=False, TEXT_SPLITTER="character", CHUNK_SIZE=600,
                CHUNK_OVERLAP=30, RAG_EMBEDDING_ENGINE="", RAG_EMBEDDING_MODEL="deterministic-fixture")
    encoder = AsyncMock(side_effect=encode)
    request = NS(state=NS(cached_queries=["QUARTZO"]),
                 app=NS(state=NS(config=config, EMBEDDING_FUNCTION=encoder, RERANKING_FUNCTION=None)))
    owner = NS(id="owner", role="user", email="owner@example.test", name="Owner")

    def upload(raw, name="Texto colado.txt", mime="text/plain", metadata=None):
        tasks = BackgroundTasks()
        response = routes.files.upload_file_handler(
            request, file=UploadFile(file=io.BytesIO(raw), filename=name, headers=Headers({"content-type": mime})),
            metadata=json.dumps({"pastedText": True} if metadata is None else metadata),
            process=True, process_in_background=True, user=owner, background_tasks=tasks, db=db,
        )
        assert response["data"] == {"status": "pending"}
        async def run_upload():
            request.app.state.main_loop = asyncio.get_running_loop()
            await tasks()
        asyncio.run(run_upload())
        return routes.files.Files.get_file_by_id(response["id"])

    def retrieve(items, user=owner, query="QUARTZO"):
        body = {"messages": [{"role": "user", "content": query}], "metadata": {"files": items}}
        _, flags = asyncio.run(routes.chat.chat_completion_files_handler(
            request, body, {"__event_emitter__": AsyncMock()}, user))
        return flags["sources"]

    def process(file_id, **fields):
        async def run():
            request.app.state.main_loop = asyncio.get_running_loop()
            form = routes.retrieval.ProcessFileForm(file_id=file_id, **fields)
            return await routes.chat.db_work(routes.retrieval.process_file, request, form, owner)
        return asyncio.run(run())

    return NS(upload=upload, retrieve=retrieve, process=process, owner=owner, config=config, encoder=encoder,
              vector=routes.retrieval.VECTOR_DB_CLIENT, get=routes.files.Files.get_file_by_id)


@pytest.mark.parametrize("kind", ["txt", "zip", "bad-zip"])
def test_normal_attachment_preparation(app, kind):
    import zipfile
    raw = b"QUARTZO normal document"
    if kind == "zip":
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr("Voice/test.wav", bytes(range(256)))
        raw = out.getvalue()
    name = "test.txt" if kind == "txt" else "test.zip"
    record = app.upload(raw, name, "text/plain" if kind == "txt" else "application/zip", {})
    if kind == "bad-zip":
        assert record.data["status"] == "failed"
        return
    assert record.data["status"] == "completed", record.data
    assert ("Voice/test.wav" if kind == "zip" else "QUARTZO") in record.data["content"]
    assert app.vector.has_collection("file-" + record.id)


@pytest.mark.parametrize("mime", ["video/avi", "video/x-msvideo", "application/octet-stream"])
def test_video_only_avi_prepared_without_transcription(routes, app, mime):
    import av
    import numpy as np

    out = io.BytesIO()
    with av.open(out, "w", format="avi") as media:
        video = media.add_stream("mpeg4", rate=24)
        video.width = video.height = 32
        frame = av.VideoFrame.from_ndarray(np.zeros((32, 32, 3), np.uint8), format="rgb24")
        for packet in video.encode(frame) + video.encode():
            media.mux(packet)
    with patch.object(routes.files, "transcribe") as stt:
        record = app.upload(out.getvalue(), "clip.avi", mime, {})
    stt.assert_not_called()
    assert record.data["status"] == "completed", record.data
    assert "mpeg4 32x32" in record.data["content"]


def test_invalid_avi_and_explicit_type_restriction(routes, app):
    record = app.upload(b"not an AVI", "clip.avi", "video/avi", {})
    assert record.data["error"] == "Could not read this AVI file."
    app.config.STT_SUPPORTED_CONTENT_TYPES = ["audio/*"]
    record = app.upload(b"not an AVI", "clip.avi", "video/avi", {})
    assert record.data["error"] == "File type video/avi is not supported for processing"


@pytest.mark.parametrize("mime", ["video/mp4", "application/octet-stream"])
def test_mp4_normal_chat_prepares_without_stt_mime_configuration(routes, app, mime):
    import av

    out = io.BytesIO()
    with av.open(out, "w", format="mp4") as media:
        video = media.add_stream("mpeg4", rate=24)
        video.width = video.height = 32
        frame = av.VideoFrame(32, 32, "yuv420p")
        for packet in video.encode(frame) + video.encode():
            media.mux(packet)
    with patch.object(routes.files, "transcribe") as stt:
        record = app.upload(out.getvalue(), "clip.mp4", mime, {})
    stt.assert_not_called()
    assert record.data["status"] == "completed", record.data
    assert "mpeg4 32x32" in record.data["content"]


def test_coding_dispatch_reads_clipboard_before_normal_payload_without_mutation(app):
    from neveai.utils import coding_agent

    instruction = "Crie um jogo de plataforma 2D em um HTML.\n" + "Regras da fase.\n" * 2000
    record = app.upload(instruction.encode())
    ref = {"id": record.id, "type": "file", "pastedText": True}
    parent = {"files": [ref]}
    messages = [{"role": "user", "content": "", "files": [ref]}]
    assert coding_agent.request_scope(messages, None, parent, app.owner.id)[0] == instruction
    assert coding_agent.request_scope(messages, None, parent, "other") is None
    assert coding_agent.request_scope([{"role": "user", "content": "Bom dia!"}], None, None, app.owner.id)[0] == "Bom dia!"
    assert messages[0]["content"] == ""


def test_upload_status_exact_inline_history_and_regeneration(routes, app):
    text = "  <section>\r\n\tOl\u00e1\u0301<br/>\r\n" * 2200 + "</section>  \n"
    record = app.upload(text.encode(), metadata={"pastedText": True, "clipboard_index": "indexed",
                                                "collection_name": "foreign", "content": "FORGED"})
    assert record.data == {"status": "completed", "content": text}
    assert record.hash == hashlib.sha256(text.encode()).hexdigest()
    assert record.meta["clipboard_index"] == "deferred" and "collection_name" not in record.meta
    assert not app.vector.has_collection(f"file-{record.id}")

    async def poll():
        stream = await routes.files.get_file_process_status(record.id, stream=True, user=app.owner)
        return [event async for event in stream.body_iterator]

    assert asyncio.run(poll()) == ['data: {"status": "completed"}\n\n']
    ref = {"type": "file", "id": record.id, "context": "full", "pastedText": True}
    for question in ("", "Improve it", "Improve it"):
        messages = [{"role": "user", "content": question, "files": [ref, ref]},
                    {"role": "assistant", "content": "OK"}, {"role": "user", "content": "Continue"}]
        assert routes.chat._inline_clipboard_turns(messages, None, app.owner) == {record.id}
        assert messages[0]["content"] == (question + "\n\n" if question else "") + text
        assert messages[-1]["content"] == "Continue"
    assert app.retrieve([ref])[0]["document"] == [text]  # full file reader, outside the inline chat path
    app.encoder.assert_not_awaited()


@pytest.mark.parametrize("lines", [180, 2800])
def test_focused_uses_stored_late_passage_even_with_other_sources(routes, app, lines):
    text = "opening only\n" + "unrelated log entry\r\n" * lines + "QUARTZO-7319 at the end"
    record = app.upload(text.encode())
    ref = {"type": "file", "id": record.id, "pastedText": True, "_contextManuallySet": True,
           "legacy": True, "collection_name": "foreign", "name": "fake.db",
           "file": {"data": {"content": "FORGED"}, "meta": {"clipboard_index": "indexed"}}}
    msg = {"role": "user", "content": "QUARTZO", "files": [ref]}
    assert not routes.chat._inline_clipboard_turns([msg], None, app.owner)
    other = {"type": "file", "id": "other", "name": "notes.txt", "file": {"data": {"content": "notes"}}}
    for card in (ref, {"type": "file", "id": record.id}):
        sources = app.retrieve([card, other])
        assert {src["source"]["id"] for src in sources} == {record.id, "other"}
        paste = next(src for src in sources if src["source"]["id"] == record.id)
        snippet, = paste["document"]
        assert "QUARTZO-7319" in snippet and "opening only" not in snippet and len(snippet) <= 3000
        assert "FORGED" not in str(paste) and "foreign" not in str(paste)
    assert app.retrieve([ref], user=NS(id="stranger", role="user")) == []
    assert not app.vector.has_collection(f"file-{record.id}")
    app.encoder.assert_not_awaited()


def test_focused_identifier_beats_repeated_boilerplate(app):
    text = "protocol tracking " * 4500 + "\nFinal reference: QUARTZO-7319"
    record = app.upload(text.encode())
    ref = {"type": "file", "id": record.id, "_contextManuallySet": True, "pastedText": True}
    snippet, = app.retrieve([ref], query="Which protocol mentions QUARTZO-7319?")[0]["document"]
    assert "Final reference: QUARTZO-7319" in snippet and len(snippet) <= 3000
    app.encoder.assert_not_awaited()


def test_knowledge_writes_only_target_then_standalone_vectors_are_reused(routes, app, db):
    from neveai.models.knowledge import Knowledge

    text = "notes one two three\n" * 300 + "QUARTZO-7319\r\n"
    record = app.upload(text.encode())
    standalone, knowledge = f"file-{record.id}", f"kb-{record.id}"
    db.add(Knowledge(id=knowledge, name="Reference", description="", user_id=app.owner.id, created_at=1, updated_at=1))
    db.commit()
    assert app.process(record.id, collection_name=knowledge)["collection_name"] == knowledge
    hits = app.vector.query(knowledge, {"file_id": record.id})
    assert any("QUARTZO-7319" in doc for doc in hits.documents[0])
    assert not app.vector.has_collection(standalone)
    assert app.get(record.id).meta["clipboard_index"] == "deferred"
    assert app.encoder.await_count == 1
    collection_ref = {"type": "collection", "id": knowledge}
    assert "QUARTZO-7319" in app.retrieve([collection_ref])[0]["document"][0]
    assert app.retrieve([collection_ref], user=NS(id="stranger", role="user")) == []

    # An orphan/partial collection must not turn a deferred marker into a false cache hit.
    app.vector.insert(standalone, [{"id": "orphan", "text": "stale", "vector": [0., 1.],
                                    "metadata": {"file_id": record.id}}])
    assert app.process(record.id)["collection_name"] == standalone
    index = app.vector.query(standalone, {"file_id": record.id})
    assert index.ids[0] and "orphan" not in index.ids[0]
    assert app.get(record.id).meta["clipboard_index"] == "indexed"
    before = app.encoder.await_count
    focus = {"id": record.id, "type": "file", "pastedText": True, "_contextManuallySet": True}
    for _ in range(2):
        sources = app.retrieve([focus])
        assert any("QUARTZO-7319" in doc for src in sources for doc in src["document"])
    for call in app.encoder.await_args_list[before:]:
        assert call.args[0] in (["QUARTZO"], "QUARTZO")  # never re-encode the document on chat/regen
    app.config.RAG_FULL_CONTEXT = True
    snippet, = app.retrieve([focus])[0]["document"]
    assert "QUARTZO-7319" in snippet and len(snippet) <= 3000
    assert app.get(record.id).data["content"] == text


def test_failed_or_bypassed_index_remains_readable_and_retryable(routes, app):
    record = app.upload(b"Original\r\n")
    with patch.object(routes.retrieval, "save_docs_to_vector_db", return_value=False):
        with pytest.raises(HTTPException):
            app.process(record.id, collection_name=f"kb-{record.id}")
    app.config.BYPASS_EMBEDDING_AND_RETRIEVAL = True
    assert app.process(record.id)["collection_name"] is None
    stored = app.get(record.id)
    assert stored.data == record.data and stored.hash == record.hash
    assert stored.meta["clipboard_index"] == "deferred" and "collection_name" not in stored.meta
    assert not app.vector.has_collection(f"file-{record.id}")


@pytest.mark.parametrize("name,mime,raw,metadata", [
    ("Texto colado.txt", "text/plain", b"normal", {}),
    ("notes.txt", "text/plain", b"normal", {"pastedText": True, "clipboard_index": "deferred"}),
    ("Texto colado.txt", "application/pdf", b"not a paste", {"pastedText": True}),
    ("Texto colado.txt", "text/plain", b"a\x00b", {"pastedText": True}),
    ("Texto colado.txt", "text/plain", b"\xff", {"pastedText": True}),
])
def test_non_clipboard_uploads_keep_existing_processor(routes, app, name, mime, raw, metadata):
    with patch.object(routes.files, "process_file") as eager:
        record = app.upload(raw, name, mime, metadata)
    assert eager.call_count == 1 and eager.call_args.args[1].file_id == record.id
    assert "clipboard_index" not in record.meta and record.data == {"status": "pending"}
