import asyncio
import json
import os
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from neveai.utils import generated_code_review as review


def message(content):
    return {"role":"assistant", "type":"message", "content":[{"type":"output_text","text":content}]}


def test_review_locates_code_not_thinking_and_preserves_named_entry_and_siblings(monkeypatch):
    markdown = "Aqui está **Faroeste Solar**.\n\n```html Faroeste.html\n<html>broken</html>\n```\n\n```css ui.css\np{}\n```\n\nBoa diversão."
    output = [{"type":"reasoning","role":"assistant","content":[{"type":"output_text","text":"```html\nignored\n```"}]}, message(markdown)]
    edit = AsyncMock(return_value=("<html>fixed</html>", {"input_tokens":42}))
    monkeypatch.setattr(review,"edit_completion",edit)
    metadata = {"coding_language":"pt-BR", "coding_review":{"runtime_id":"local/q", "instruction":"Build a game","project_context":[]}}
    result = asyncio.run(review.review_generated_code(SimpleNamespace(headers={}),metadata,"user",output,"stop"))
    assert result == ({"input_tokens":42}, True)
    target = edit.await_args.args[1]["artifact_edit"]
    assert target["name"] == "Faroeste.html"
    assert target["preview_files"] == [{"path":"Faroeste.html","content":"<html>broken</html>\n"},{"path":"ui.css","content":"p{}\n"}]
    assert edit.await_args.kwargs["reviewing"] is True
    assert output[1]["content"][0]["text"] == markdown.replace("broken","fixed")
    assert "ignored" in output[0]["content"][0]["text"]


def test_review_does_not_replace_prose_or_retry_a_truncated_response(monkeypatch):
    edit = AsyncMock()
    monkeypatch.setattr(review,"edit_completion",edit)
    metadata = {"coding_review":{"runtime_id":"local/q","instruction":"Build a game","project_context":[]}}
    for text, finish in [("No code in this answer.", "stop"), ("```html\n<main>Oops", "stop"),
                         ("```html\n<main>Oops\n```", "length")]:
        output = [message(text)]
        assert asyncio.run(review.review_generated_code(None,metadata,"user",output,finish)) == (None,False)
        assert output[0]["content"][0]["text"] == text
    edit.assert_not_awaited()


def test_unexpected_review_failure_preserves_the_complete_original(monkeypatch):
    monkeypatch.setattr(review, "edit_completion", AsyncMock(side_effect=RuntimeError("unavailable reviewer")))
    text = "Resposta normal.\n```html Game.html\n<title>Faroeste</title>\n```"
    output = [message(text)]
    metadata = {"coding_review":{"runtime_id":"local/q","instruction":"Build a game","project_context":[]}}
    assert asyncio.run(review.review_generated_code(None,metadata,"user",output,"stop")) == (None,False)
    assert output == [message(text)]


def test_recovery_review_does_not_test_the_wrong_file_or_retry_a_truncated_draft(monkeypatch):
    edit, status = AsyncMock(), AsyncMock()
    monkeypatch.setattr(review, "edit_completion", edit)
    monkeypatch.setattr(review, "emit_coding_step", status)
    metadata = {"coding_language":"pt-BR", "coding_review":{"recovery_target":{"name":"app.js"}}}
    for text, finish in [("```js other.js\nlet k=2\n```", "stop"), ("```js app.js\nlet k=2\n```", "length")]:
        out = [message(text)]
        assert asyncio.run(review.review_generated_code(SimpleNamespace(headers={}),metadata,"owner",out,finish)) == (None, False)
        assert out == [message(text)]
    assert status.await_count == 2
    edit.assert_not_awaited()


@pytest.mark.parametrize("accepted", [True, False])
def test_incomplete_fallback_gets_one_verified_attempt_on_the_original_file(monkeypatch, accepted):
    original = '<html><script>button.onclick=begin;</script></html>'
    updated = original.replace('onclick=begin', 'onclick=resume')
    snippets = 'Replace the callback:\n```js\nbutton.onclick=resume;\n```'
    spec = {"runtime_id":"local/q", "instruction":"Resume after pausing", "project_context":[],
            "recovery_target":{"name":"game.html", "source":original, "complete_html":True}}
    edit = AsyncMock(return_value=(updated if accepted else original, {"input_tokens":150}))
    emit = AsyncMock()
    monkeypatch.setattr(review, "edit_completion", edit)
    monkeypatch.setattr(review, "emit_coding_step", emit)
    output = [message(snippets)]
    assert asyncio.run(review.review_generated_code(SimpleNamespace(headers={}), {"coding_review":spec},
                                                     "owner", output, "stop")) == ({"input_tokens":150}, accepted)
    edit.assert_awaited_once()
    target = edit.await_args.args[1]["artifact_edit"]
    assert target["source"] == original and target["revision_guidance"] == snippets and target["apply_guidance"]
    assert output == [message(f'```html game.html\n{updated}\n```' if accepted else snippets)]
    if not accepted:
        assert emit.await_args.kwargs["coding_phase"] == "incomplete_recovery"


@pytest.mark.skipif(not os.getenv("NEVE_TEST_GENERATED_REVIEW_PORT"), reason="Requires the idle Qwen4 and the saved game")
def test_saved_normal_answer_is_reviewed_and_reports_live_usage_in_portuguese(monkeypatch):
    port = int(os.environ["NEVE_TEST_GENERATED_REVIEW_PORT"])
    base = f"http://127.0.0.1:{port}"
    slots = httpx.get(base + "/slots").json()
    assert all(not slot["is_processing"] for slot in slots)
    model = httpx.get(base + "/v1/models").json()["data"][0]["id"]
    assert "Qwen4" in model
    manager = SimpleNamespace(_ports={model: port}, _loaded={model: SimpleNamespace(n_ctx=slots[0]["n_ctx"])},
                              is_model_loaded=lambda _: True, get_reasoning_control=AsyncMock(return_value="qwen4_effort"))
    monkeypatch.setitem(sys.modules, "neveai.routers.llamacpp", SimpleNamespace(model_manager=manager))
    emit = AsyncMock()
    monkeypatch.setitem(sys.modules, "neveai.socket.main", SimpleNamespace(get_event_emitter=lambda _: emit))
    db = Path(__file__).parent / "data/neve.db"
    with sqlite3.connect(db.as_uri()+"?mode=ro", uri=True) as conn:
        saved = conn.execute("select chat from chat where id=?", ("ec8b04e6-6ecd-4de3-a611-b40e34e4d95b",)).fetchone()
    turns = json.loads(saved[0])["history"]["messages"]
    user = turns["5af5804c-5af3-4367-9c12-561fc5c17423"]
    reply = turns["840f1a75-4ac8-4d98-bb92-feeb75be826e"]
    output = reply.get("output") or [message(reply["content"].split("</details>")[-1])]
    part, begin, end, target = review.locate_review(output)
    prefix, suffix = part["text"][:begin], part["text"][end:]
    metadata = {"coding_language":"pt-BR","chat_id":"local:qa","message_id":"reply",
                "coding_review":{"runtime_id":model,"instruction":user["content"],"project_context":[]}}
    usage, changed = asyncio.run(review.review_generated_code(
        SimpleNamespace(headers={"accept-language":"en-US"}),metadata,"user",output,"stop"))
    assert changed
    assert part["text"].startswith(prefix) and part["text"].endswith(suffix)
    assert "<title>" in target["source"] and len(part["text"]) > 50000
    events = [call.args[0] for call in emit.await_args_list]
    status = [event["data"]["description"] for event in events if event["type"] == "status"]
    assert status[0] == "Revisando o código gerado."
    assert status[-1] == "Correção aplicada à resposta original."
    snapshots = [event["data"]["usage"] for event in events if event["type"] == "chat:completion"]
    assert usage == snapshots[-1]
    assert usage["input_tokens"] > 0 and usage["tokens_per_second"] > 0
    assert any(entry["coding_inference_call"] == usage["coding_inference_call"] and
               0 < entry["output_tokens"] < usage["output_tokens"] for entry in snapshots), "Expected live progress before the final usage"
