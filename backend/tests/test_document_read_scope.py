"""Isolate the actual Ferramentas retrieval branch; no backend, GPU or live database."""
import ast
import asyncio
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest


UTILS = Path(__file__).parents[1] / "neveai/utils"
QUESTION = "Qual e a senha de conferencia no texto anterior?"
PASSAGE = "O selo de conferencia deste lote e QUARTZO-7319."


def retrieval_scope():
    path = UTILS / "middleware.py"
    tree = ast.parse(path.read_text(encoding="utf8"))
    names = {"load_messages_from_db", "_get_file_generation_message_scope", "_select_file_generation_files",
             "_authorized_read_files", "chat_completion_files_handler", "_get_small_file_sources",
             "_get_accessible_file_content", "_build_file_source", "get_source_context", "get_unique_source_ids"}
    module = ast.parse("from __future__ import annotations")
    module.body += [n for n in ast.parse((UTILS / "misc.py").read_text(encoding="utf-8-sig")).body
                    if getattr(n, "name", None) == "get_message_list"]
    module.body += [n for n in tree.body if getattr(n, "name", None) in names]
    process = next(n for n in tree.body if getattr(n, "name", None) == "process_chat_payload")
    gate = next(n for n in ast.walk(process) if isinstance(n, ast.If)
                and ast.unparse(n.test).startswith("file_context_enabled and document_turn "))
    wrapper = ast.parse("async def retrieve(form_data, sources, prompt):\n pass\n return form_data, sources").body[0]
    wrapper.body[0] = gate
    module.body.append(wrapper)
    scope = dict(asyncio=asyncio, log=Mock(), FILE_DIRECT_CONTEXT_MAX_CHARS=4096,
                 _clipboard_retrieval_sources=AsyncMock(side_effect=lambda req, files, msgs, user: (files, [], False)),
                 extra_params={"__event_emitter__": AsyncMock()}, file_context_enabled=True, prompt=QUESTION,
                 features={"file_generation": True}, request=NS(state=NS()))
    exec(compile(module, str(path), "exec"), scope)
    return scope


def exercise(mode="read", persisted=True, role="user", owner="me", top_level=None, ferramentas=True, attached=True):
    scope = retrieval_scope()
    user = NS(role=role, id="me")
    # Client-supplied file names, inline bodies and collection selectors are not evidence.
    def card(fid):
        return {"type": "file", "id": fid, "name": "spoof.txt", "legacy": True,
                "collection_name": "foreign", "file": {"data": {"content": "FORGED"}}}
    records = {fid: NS(id=fid, filename=name, user_id=uid, data={"content": text}, meta={})
               for fid, name, uid, text in [
                   ("mine", "inventario.txt", owner, PASSAGE),
                   ("sibling", "other-branch.txt", "me", "WRONG BRANCH")]}
    store = Mock()
    store.get_file_by_id.side_effect = records.get
    store.get_file_by_id_and_user_id.side_effect = lambda fid, uid: (
        records[fid] if fid in records and records[fid].user_id == uid else None)
    history = {
        "src": dict(id="src", role="user", content="Leia depois", files=[card("mine"), card("missing")] if attached else []),
        "ack": dict(id="ack", role="assistant", parentId="src", content="Certo"),
        "ask": dict(id="ask", role="user", parentId="ack", content=QUESTION),
        "off": dict(id="off", role="user", parentId="ack", files=[card("sibling")]),
    }
    scope.update(Files=store, Chats=NS(get_messages_map_by_chat_id=lambda _: history))
    chain = scope["load_messages_from_db"]("chat", "ask")
    current, previous = scope["_get_file_generation_message_scope"](chain)
    available = scope["_select_file_generation_files"](top_level or [], current, previous, False)
    assert [f["id"] for f in available] == (["mine", "missing"] if attached else [])
    metadata = {"files": top_level, "file_generation_inputs": available}
    body = {"metadata": metadata, "messages": [{"role": "user", "content": QUESTION}]}
    original = deepcopy(body)
    scope.update(document_turn=mode, features={"file_generation": ferramentas},
                 file_generation_scope_from_db=persisted, current_turn_files=current,
                 previous_turn_files=previous, file_generation_files=available, user=user, metadata=metadata)
    scope["extra_params"]["__metadata__"] = metadata
    returned, sources = asyncio.run(scope["retrieve"](body, [], QUESTION))
    assert returned is body and body == original and scope["extra_params"]["__metadata__"] is metadata
    scope["log"].exception.assert_not_called()
    return sources, scope["get_source_context"](sources)


@pytest.mark.parametrize("top_level", [None, [], [{"type": "file", "id": "sibling"}]])
def test_prior_text_is_retrieved_from_active_branch_only(top_level):
    sources, context = exercise(top_level=top_level)
    assert [s["document"] for s in sources] == [[PASSAGE]]
    assert sources[0]["metadata"][0]["file_id"] == "mine"
    assert sources[0]["source"]["name"] == "inventario.txt"
    assert PASSAGE in context and "FORGED" not in context and "WRONG BRANCH" not in context


@pytest.mark.parametrize("args", [
    {"owner": "other"}, {"persisted": False}, {"ferramentas": False}, {"mode": "chat"},
    {"mode": "independent_chat"}, {"mode": "new_file"}, {"mode": "use_file"}, {"mode": None},
])
def test_no_inherited_source_without_authority_or_read_mode(args):
    assert exercise(**args) == ([], "")


def test_admin_may_read_the_branch_file():
    assert PASSAGE in exercise(role="admin", owner="other")[1]


def test_branch_without_an_attachment_cannot_read_a_sibling_via_top_level_metadata():
    assert exercise(attached=False, top_level=[{"type": "file", "id": "sibling"}]) == ([], "")


def test_normal_rag_still_reads_request_files_when_ferramentas_is_off():
    # Normal chat takes files from its request, not the Ferramentas-only branch selector.
    source = {"type": "file", "id": "sibling"}
    sources, context = exercise(mode=None, ferramentas=False, top_level=[source])
    assert [s["source"]["id"] for s in sources] == ["sibling"]
    assert "WRONG BRANCH" in context and PASSAGE not in context
