import importlib.util
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neveai.models.chat_messages import ChatMessage, ChatMessages
from neveai.models.chats import Chat


@pytest.fixture
def client(monkeypatch):
    # Load the actual router/session decorator against the suite's disposable DB,
    # without booting websocket services or reading the installation's config.
    auth = SimpleNamespace(get_verified_user=lambda: SimpleNamespace(id="owner", role="user"),
                           get_admin_user=lambda: SimpleNamespace(id="admin", role="admin"))
    monkeypatch.setitem(sys.modules, "neveai.utils.auth", auth)
    monkeypatch.setitem(sys.modules, "neveai.socket.main", SimpleNamespace(get_event_emitter=None))
    monkeypatch.setitem(sys.modules, "neveai.config", SimpleNamespace(ENABLE_ADMIN_CHAT_ACCESS=False, ENABLE_ADMIN_EXPORT=True))
    monkeypatch.setitem(sys.modules, "neveai.utils.access_control", SimpleNamespace(has_permission=None))
    source = Path(__file__).resolve().parents[2] / "neveai/routers/chats.py"
    spec = importlib.util.spec_from_file_location("snapshot_test_router", source)
    router = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(router)
    app = FastAPI()
    app.include_router(router.router)
    with TestClient(app, raise_server_exceptions=False) as session:
        yield session


def snapshot():
    return {"title": "Branches", "models": ["m"], "params": {"custom": 1}, "custom": {"keep": True},
            "history": {"currentId": "b", "treeMeta": 1, "messages": {
                "root": {"id": "root", "role": "user", "childrenIds": ["a", "b"], "content": "hello"},
                "a": {"id": "a", "parentId": "root", "role": "assistant", "content": "alternate", "sources": [{"x": 1}]},
                "b": {"id": "b", "parentId": "root", "role": "assistant", "content": "", "done": False},
            }}}


def test_create_save_reload_export_and_message_mirror(client, db):
    chat = snapshot()
    nodes = chat["history"]["messages"]
    response = client.post("/new/snapshot", json={"chat": chat, "folder_id": "folder"})
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert set(receipt) == {"id", "title", "created_at", "updated_at", "pinned", "archived", "folder_id"}
    assert receipt["folder_id"] == "folder"
    path = "/" + receipt["id"]
    assert client.get(path).json()["chat"] == {**chat, "messages": [nodes["root"], nodes["b"]]}
    assert db.query(ChatMessage).count() == 3

    history = deepcopy(chat["history"])
    history["currentId"] = "a"
    history["messages"]["a"]["content"] += " edited"
    response = client.post(path + "/snapshot", json={"chat": {"history": history, "files": [{"id": "file"}]}})
    assert response.status_code == 200
    expected = {**chat, "history": history, "files": [{"id": "file"}],
                "messages": [nodes["root"], history["messages"]["a"]]}
    assert client.get(path).json()["chat"] == expected
    assert client.get("/all").json()[0]["chat"] == expected
    assert db.get(ChatMessage, receipt["id"] + "-a").content == "alternate edited"


@pytest.mark.parametrize("projection", [{"message_ids": ["root", "a"]}, {"message_ids": []},
                                        {"chat_messages": [{"role": "tool", "content": "outlet override"}]}])
def test_noncurrent_and_explicit_projections(client, projection):
    chat = snapshot()
    form = {"chat": chat}
    if "chat_messages" in projection:
        expected = chat["messages"] = projection["chat_messages"]
    else:
        form.update(projection)
        expected = [chat["history"]["messages"][key] for key in projection["message_ids"]]
    receipt = client.post("/new/snapshot", json=form).json()
    assert client.get("/" + receipt["id"]).json()["chat"] == {**chat, "messages": expected}


def test_legacy_create_update_import_and_linear_only_chats_remain_verbatim(client):
    chat = snapshot()
    chat["messages"] = [{"role": "system", "content": "not derived from history"}]
    for path, form in [("/new", {"chat": chat}), ("/import", {"chats": [{"chat": chat}]})]:
        result = client.post(path, json=form).json()
        row = result[0] if path == "/import" else result
        assert row["chat"] == chat
        history = {**chat["history"], "currentId": "a"}
        assert client.post("/" + row["id"], json={"chat": {"history": history}}).json()["chat"] == {**chat, "history": history}
    for original in [{"messages": [{"role": "tool", "content": "import"}]}, {"history": chat["history"]}]:
        assert client.post("/new", json={"chat": original}).json()["chat"] == original


def test_invalid_snapshots_and_foreign_writes_do_not_modify_chat(client, db):
    chat = snapshot()
    receipt = client.post("/new/snapshot", json={"chat": chat}).json()
    path = "/" + receipt["id"]
    original = client.get(path).json()
    cyclic = deepcopy(chat)
    cyclic["history"]["messages"]["root"]["parentId"] = "b"
    for malformed in [{"chat": cyclic}, {"chat": {"title": "missing tree"}}, {"chat": chat, "message_ids": ["missing"]}]:
        assert client.post(path + "/snapshot", json=malformed).status_code == 422
    assert client.get(path).json() == original
    row = db.get(Chat, receipt["id"])
    row.user_id = "other"
    db.commit()
    assert client.post(path + "/snapshot", json={"chat": chat}).status_code == 401


def test_snapshot_commit_failure_returns_no_receipt_and_rolls_back(client, db, monkeypatch):
    chat = snapshot()
    path = "/" + client.post("/new/snapshot", json={"chat": chat}).json()["id"]
    original = client.get(path).json()
    chat["history"]["messages"]["a"]["content"] += " changed"

    def fail(*args, **kwargs):
        raise RuntimeError("mirror write failed")

    monkeypatch.setattr(ChatMessages, "upsert_message", fail)
    for target in [path, "/new"]:
        assert client.post(target + "/snapshot", json={"chat": chat}).status_code == 500
    assert client.get(path).json() == original
    assert db.query(Chat).count() == 1
    assert db.get(ChatMessage, original["id"] + "-a").content == "alternate"


@pytest.mark.parametrize(("tip", "expected"), [(None, []), ("missing", []), ('b."x"', ["0", 'b."x"'])])
def test_sparse_imported_ancestry_matches_client_projection(tip, expected):
    from neveai.models.chats import ChatSnapshotForm

    nodes = {'b."x"': {"id": 'b."x"', "parentId": 0}, "0": {"id": "0", "parentId": "missing"}}
    chat = {"history": {"currentId": tip, "messages": nodes}}
    result = ChatSnapshotForm(chat=chat)
    assert result.chat["messages"] == [nodes[key] for key in expected]
    assert result.chat["history"] == chat["history"] and "messages" not in chat


def test_thousand_message_wire_sizes(client):
    def key(i):
        return f"00000000-0000-4000-8000-{i:012d}"

    messages = [{"id": key(i), "parentId": key(i - 1) if i else None,
                 "childrenIds": [key(i + 1)] if i < 999 else [],
                 "role": "assistant" if i % 2 else "user", "timestamp": 1700000000 + i,
                 "content": "x" * 2200, "custom": {"flag": True}} for i in range(1000)]
    chat = {"models": ["m"], "history": {"currentId": key(999), "messages": {m["id"]: m for m in messages}},
            "files": [], "params": {}}
    path = "/" + client.post("/new/snapshot", json={"chat": chat}).json()["id"]
    messages[-1]["content"] = "y" * 2200
    legacy = client.post(path, json={"chat": {**chat, "messages": messages}})
    messages[-1]["content"] = "z" * 2200
    compact = client.post(path + "/snapshot", json={"chat": chat})
    assert legacy.status_code == compact.status_code == 200
    before, after = len(legacy.request.content), len(compact.request.content)
    assert after < before * 0.51
    assert len(compact.content) < 256 < len(legacy.content)
    assert client.get(path).json()["chat"]["messages"] == messages
    print(f"1000 messages: request {before} -> {after} B; response {len(legacy.content)} -> {len(compact.content)} B")
