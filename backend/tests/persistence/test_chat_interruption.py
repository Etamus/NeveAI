import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from neveai.models.chats import ChatForm, Chats


def create_chat(**fields):
    messages = {
        "other": {"role": "assistant", "id": "other", "content": "other branch", "done": True},
        "reply": {"role": "assistant", "id": "reply", "content": "partial", "done": False, **fields},
    }
    return Chats.insert_new_chat("user", ChatForm(chat={"history": {"currentId": "other", "messages": messages}}))


def emit(chat_id, events):
    # Exercise the real emitter and disposable DB, without starting the socket server.
    path = Path(__file__).resolve().parents[2] / "neveai/socket/main.py"
    emitter = next(n for n in ast.parse(path.read_text(encoding="utf-8")).body
                   if isinstance(n, ast.FunctionDef) and n.name == "get_event_emitter")
    at_notification = []

    async def notify(*args, **kwargs):
        at_notification.append(Chats.get_chat_by_id(chat_id).chat["history"])

    scope = {"Chats": Chats, "asyncio": asyncio, "sio": SimpleNamespace(emit=notify)}
    exec(compile(ast.Module(body=[emitter], type_ignores=[]), str(path), "exec"), scope)
    send = scope["get_event_emitter"]({"chat_id": chat_id, "message_id": "reply", "user_id": "user"})

    async def run():
        for event in events:
            await send(event)

    asyncio.run(run())
    return at_notification


def test_stop_persisted_before_notification_and_survives_reopen():
    chat = create_chat()
    history, = emit(chat.id, [{"type": "chat:tasks:cancel", "data": {"interrupted": True}}])
    assert history["currentId"] == "other"
    assert history["messages"]["other"] == chat.chat["history"]["messages"]["other"]
    assert history["messages"]["reply"] == {**chat.chat["history"]["messages"]["reply"],
                                          "done": True, "generationInterrupted": True}
    assert Chats.get_chat_by_id(chat.id).chat["history"] == history
    Chats.set_message_interrupted(chat.id, "reply", False)
    assert not Chats.get_chat_by_id(chat.id).chat["history"]["messages"]["reply"]["generationInterrupted"]


def test_stop_keeps_partial_usage_through_cancel_event_and_reload():
    chat = create_chat()
    usage = {"prompt_tokens": 25, "predicted_per_second": 60, "context_window": 8192}
    Chats.set_message_interrupted(chat.id, "reply", True, {"content": "partial", "usage": usage})
    emit(chat.id, [{"type": "chat:tasks:cancel", "data": {"interrupted": True}}])
    assert Chats.get_chat_by_id(chat.id).chat["history"]["messages"]["reply"]["usage"] == usage


def test_correction_stop_between_steps_survives_reload():
    steps = [{"action": "artifact_edit", "step": 1, "description": "Read excerpt.", "done": True}]
    chat = create_chat(artifact_edit=True, statusHistory=steps, content="")
    snapshots = emit(chat.id, [{"type": "chat:tasks:cancel", "data": {"interrupted": True}}])
    for history in [*snapshots, Chats.get_chat_by_id(chat.id).chat["history"]]:
        reply = history["messages"]["reply"]
        assert reply["done"] and reply["generationInterrupted"] and reply["artifact_edit"]
        assert reply["statusHistory"] == steps and history["currentId"] == "other"


def test_exception_cleanup_is_not_a_user_stop():
    chat = create_chat(error={"content": "failure"})
    snapshots = emit(chat.id, [{"type": "chat:message:error", "data": {"error": {"content": "failure"}}},
                               {"type": "chat:tasks:cancel"}])
    assert all("generationInterrupted" not in history["messages"]["reply"] for history in snapshots)


@pytest.mark.parametrize("terminal", [{"error": {"content": "failed"}}, {"done": True}])
def test_late_stop_cannot_overwrite_terminal_message(terminal):
    chat = create_chat(**terminal)
    Chats.set_message_interrupted(chat.id, "reply", True, {"content": "stale"})
    assert Chats.get_chat_by_id(chat.id).chat == chat.chat
