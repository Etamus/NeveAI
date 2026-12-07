import asyncio
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from neveai.utils import artifact_edit as bridge
from neveai.utils.artifact_edit import project_call_usage


def test_openai_counts_include_cache_and_native_timings_supply_speed():
    reply = {"usage": {"prompt_tokens": 120, "completion_tokens": 10},
             "timings": {"prompt_n": 30, "cache_n": 90, "predicted_n": 10, "predicted_ms": 500}}
    assert project_call_usage(reply, 121, 4096) == {
        "input_tokens": 120, "output_tokens": 10, "total_tokens": 130,
        "tokens_per_second": 20, "context_window": 4096,
    }


def test_no_provider_stats_reports_only_the_measured_prompt():
    assert project_call_usage({}, 40, 2048) == {
        "input_tokens": 40, "output_tokens": 0, "total_tokens": 40, "context_window": 2048,
    }


@pytest.mark.parametrize("calls", [0, 2])
def test_bridge_emits_individual_snapshots_and_returns_only_the_last(monkeypatch, calls):
    model = "local/test"
    manager = SimpleNamespace(_loaded={model: SimpleNamespace(n_ctx=1024)}, _ports={model: 1},
                              is_model_loaded=lambda _: True, get_reasoning_control=AsyncMock(return_value="toggle"))
    monkeypatch.setitem(sys.modules, "neveai.routers.llamacpp", SimpleNamespace(model_manager=manager))
    emit = AsyncMock()
    monkeypatch.setitem(sys.modules, "neveai.socket.main", SimpleNamespace(get_event_emitter=lambda _: emit))
    monkeypatch.setattr(bridge, "node_executable", lambda: None)
    monkeypatch.setattr(bridge, "save_output", lambda *_: {"url": "/files/edited"})

    replies = iter([{"usage": {"prompt_tokens": 850, "completion_tokens": 70}},
                    {"timings": {"prompt_n": 20, "cache_n": 100, "predicted_n": 8, "predicted_per_second": 12}}])
    def respond(request):
        if request.url.path == "/apply-template":
            return httpx.Response(200, json={"prompt": "rendered"})
        if request.url.path == "/tokenize":
            return httpx.Response(200, json={"tokens": [1] * 120})
        assert request.url.path == "/v1/chat/completions"
        packet = {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}], **next(replies)}
        return httpx.Response(200, text="data: "+json.dumps(packet)+"\n\ndata: [DONE]\n\n")

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond), base_url="http://test")
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: client)
    async def drive(start, infer, step, node):
        for _ in range(calls):
            await infer({"messages": [{"role": "user", "content": "task"}]})
        return {"ok": True, "source": "revised"}
    monkeypatch.setattr(bridge, "drive", drive)
    result = asyncio.run(bridge.edit_completion(
        SimpleNamespace(headers={}), {"messages": [{"role": "user", "content": "task"}],
                                      "artifact_edit": {"name": "note.txt", "source": "original"}},
        {"chat_id": "c", "message_id": "m"}, model, "user", True))

    events = [args.args[0]["data"] for args in emit.await_args_list if args.args[0]["type"] == "chat:completion"]
    if not calls:
        assert not events and "usage" not in result
        return
    assert [event["usage"]["total_tokens"] for event in events] == [920, 128]
    assert all(event.keys() == {"model", "usage"} and event["model"] == model for event in events)
    assert result["usage"] == events[-1]["usage"] == {
        "input_tokens": 120, "output_tokens": 8, "total_tokens": 128,
        "tokens_per_second": 12, "context_window": 1024,
    }
