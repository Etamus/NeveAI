import asyncio
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from neveai.utils import artifact_edit as bridge
from neveai.utils.artifact_edit import project_call_usage
from neveai.utils.response import carry_usage_speed, normalize_usage


def test_openai_counts_include_cache_and_native_timings_supply_speed():
    reply = {"usage": {"prompt_tokens": 120, "completion_tokens": 10},
             "timings": {"prompt_n": 30, "cache_n": 90, "predicted_n": 10, "predicted_ms": 500}}
    assert project_call_usage(reply, 121, 4096) == {
        "input_tokens": 120, "output_tokens": 10, "total_tokens": 130,
        "tokens_per_second": 20, "context_window": 4096,
    }


@pytest.mark.parametrize("stats, charge, occupied", [
    ({"usage": {"prompt_tokens": 120, "completion_tokens": 10,
                "prompt_tokens_details": {"cached_tokens": 90}}}, 40, 120),
    ({"timings": {"prompt_n": 30, "cache_n": 90, "predicted_n": 10}}, 40, 120),
    ({"usage": {"prompt_tokens": 120, "completion_tokens": 10,
                "prompt_tokens_details": {"cached_tokens": 900}}}, 130, 120),
    ({"timings": {"prompt_n": 30, "cache_n": 50, "predicted_n": 10}}, 130, 80),
    ({}, 184, 120),
])
def test_revision_budget_only_discounts_cache_confirmed_by_the_runtime(stats, charge, occupied):
    assert bridge.coding_budget_charge(stats, 120, 64) == charge
    assert project_call_usage(stats, 120, 4096)["input_tokens"] == occupied


def test_publish_revision_that_only_changed_a_sibling(monkeypatch):
    manager = SimpleNamespace(_loaded={"local": SimpleNamespace(n_ctx=1024)}, _ports={"local": 1},
                              is_model_loaded=lambda _: True, get_reasoning_control=AsyncMock(return_value="toggle"))
    monkeypatch.setitem(sys.modules, "neveai.routers.llamacpp", SimpleNamespace(model_manager=manager))
    monkeypatch.setitem(sys.modules, "neveai.socket.main", SimpleNamespace(get_event_emitter=lambda _: None))
    monkeypatch.setattr(bridge, "node_executable", lambda: None)
    saved = {}
    def save(data, name, *args, **metadata):
        saved.update(data=data, name=name, **metadata)
        return {"url": "/new"}
    monkeypatch.setattr(bridge, "save_output", save)

    checks = [{"checks": [{"selector": "#total", "assert": "text", "value": "2"}]}]

    async def drive(start, *_):
        return {"ok": True, "source": start["source"], "files": {"ui.js": "const total=2;"},
                "regression_checks": checks}
    monkeypatch.setattr(bridge, "drive", drive)
    source = '<script src="ui.js"></script>'
    target = {"name": "index.html", "source": source, "mode": "edit", "instruction": "Change total",
              "preview_entry": "index.html", "preview_target": "index.html", "preview_files": [
                  {"path": "index.html", "content": source}, {"path": "ui.js", "content": "const total=1;"}]}
    result = asyncio.run(bridge.edit_completion(SimpleNamespace(headers={}), {"artifact_edit": target}, {},
                                                "local", "user", True))
    assert "/new" in result["choices"][0]["message"]["content"]
    assert saved == {"data": source.encode(), "name": "index.html", "coding_project": {
        "entry": "index.html", "target": "index.html", "siblings": [{"path": "ui.js", "content": "const total=2;"}],
        "bundled": True}, "coding_regressions": checks}
    assert target["preview_files"][1]["content"] == "const total=1;"
    with pytest.raises(bridge.EditError):
        bridge.revision_parts(bridge.preview_context(target), {"files": {"unrelated.js": "new"}}, source)


def test_no_provider_stats_reports_only_the_measured_prompt():
    assert project_call_usage({}, 40, 2048) == {
        "input_tokens": 40, "output_tokens": 0, "total_tokens": 40, "context_window": 2048,
    }


def test_missing_speed_keeps_last_measurement_without_carrying_the_old_window():
    current = project_call_usage({"usage": {"prompt_tokens": 0, "completion_tokens": 2}}, 50, 4000)
    assert carry_usage_speed(current, {"total_tokens": 3000, "tokens_per_second": 27}) == {
        "input_tokens": 50, "output_tokens": 2, "total_tokens": 52, "context_window": 4000,
        "tokens_per_second": 27,
    }


@pytest.mark.parametrize("final_speed", [{}, {"tokens_per_second": 0}, {"predicted_per_second": 35}])
def test_regular_stream_keeps_speed_until_a_new_measurement(final_speed):
    earlier = normalize_usage({"prompt_tokens": 120, "predicted_per_second": 31})
    final = normalize_usage({"prompt_tokens": 120, "completion_tokens": 25, **final_speed})
    saved = carry_usage_speed(final, earlier)
    assert saved["total_tokens"] == 145
    assert saved["tokens_per_second"] == final_speed.get("predicted_per_second", 31)


@pytest.mark.parametrize("calls", [0, 2])
@pytest.mark.parametrize("reviewing", [False, True])
def test_bridge_emits_individual_snapshots_and_returns_only_the_last(monkeypatch, calls, reviewing):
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
                                      "artifact_edit": {"name": "index.html", "source": "original", "mode": "edit", "instruction": "task"}},
        {"chat_id": "c", "message_id": "m"}, model, "user", True, reviewing=reviewing))

    statuses = [args.args[0]["data"] for args in emit.await_args_list if args.args[0]["type"] == "status"]
    assert statuses and all(status.get("placement") == ("after_content" if reviewing else "before_content") for status in statuses)
    actual_usage = result[1] if reviewing else result.get("usage")
    events = [args.args[0]["data"] for args in emit.await_args_list if args.args[0]["type"] == "chat:completion"]
    if not calls:
        assert not events and actual_usage is None
        return
    assert [event["usage"]["total_tokens"] for event in events] == [920, 128]
    assert all(event.keys() == {"model", "usage"} and event["model"] == model for event in events)
    assert actual_usage == events[-1]["usage"] == {
        "input_tokens": 120, "output_tokens": 8, "total_tokens": 128,
        "tokens_per_second": 12, "context_window": 1024, "coding_inference_call": 2,
        "peak_context_tokens": 128,
    }


@pytest.mark.parametrize("context, expected", [(8192, 131072), (32768, 262144), (131072, 524288)])
def test_task_budget_scales_independently_of_the_context_window(context, expected):
    assert bridge.coding_task_budget(context) == expected


@pytest.mark.parametrize("failure", ["prompt", "stream", "length", "window-length", "task-length", "worker-budget", "unrelated"])
def test_failed_review_preserves_draft_and_reports_limit_only_when_observed(monkeypatch, failure):
    model = "local/test"
    manager = SimpleNamespace(_loaded={model: SimpleNamespace(n_ctx=1024)}, _ports={model: 1},
                              is_model_loaded=lambda _: True, get_reasoning_control=AsyncMock(return_value="toggle"))
    emitter = AsyncMock()
    monkeypatch.setitem(sys.modules, "neveai.routers.llamacpp", SimpleNamespace(model_manager=manager))
    monkeypatch.setitem(sys.modules, "neveai.socket.main", SimpleNamespace(get_event_emitter=lambda _: emitter))
    monkeypatch.setattr(bridge, "node_executable", lambda: None)
    if failure == "task-length":
        monkeypatch.setattr(bridge, "coding_task_budget", lambda _: 90)

    def respond(request):
        if request.url.path == "/apply-template":
            return httpx.Response(200, json={"prompt": "rendered"})
        if request.url.path == "/tokenize":
            return httpx.Response(200, json={"tokens": [1] * (1024 if failure == "prompt" else 30)})
        packet = ({"error": {"type": "exceed_context_size_error"}} if failure == "stream" else
                  {"choices": [{"delta":{"content":"draft"}, "finish_reason": "length" if failure in {"length", "window-length", "task-length"} else "stop"}]})
        return httpx.Response(200, text=f"data: {json.dumps(packet)}\n\ndata: [DONE]\n\n")

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond), base_url="http://test")
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: client)

    async def drive(start, infer, step, node):
        try:
            await infer({"messages": [{"role": "user", "content": "task"}],
                         **({"max_tokens": 32} if failure == "length" else {})})
        except bridge.EditError:
            pass  # The worker can translate bridge errors into an unverified result.
        return {"ok": False, **({"limit": "budget"} if failure == "worker-budget" else {})}

    monkeypatch.setattr(bridge, "drive", drive)
    draft, _ = asyncio.run(bridge.edit_completion(
        SimpleNamespace(headers={}), {"artifact_edit": {"name": "index.html", "source": "original", "instruction": "task"}},
        {"chat_id":"c", "message_id":"m"}, model, "user", True, reviewing=True))
    statuses = [call.args[0]["data"]["description"] for call in emitter.await_args_list if call.args[0]["type"] == "status"]
    assert draft == "original"
    if failure in {"length", "unrelated"}:
        assert statuses[-1] == "O código original foi preservado."
    elif failure in {"task-length", "worker-budget"}:
        assert statuses[-2:] == ["O código original foi preservado.", "A revisão atingiu o limite de tokens."]
    else:
        assert statuses[-2:] == ["O código original foi preservado.", "A resposta atingiu o limite de tokens antes de terminar."]
