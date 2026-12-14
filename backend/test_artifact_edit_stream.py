import asyncio
import json

import httpx
import pytest

from neveai.utils.artifact_edit import TaskClock, completion_stream


def test_generating_past_eight_minutes_does_not_expire_but_total_is_absolute():
    now = [0]
    clock = TaskClock(480, 2700, lambda: now[0])
    for now[0] in range(400, 2500, 400):
        assert clock.expired() is None
        clock.progress()
    now[0] = 2700
    clock.progress()
    assert clock.expired() == "total"


def test_stalled_task_times_out_after_last_progress():
    now = [0]
    clock = TaskClock(480, 2700, lambda: now[0])
    now[0] = 375
    clock.progress()
    now[0] = 854
    assert clock.expired() is None
    now[0] += 1
    assert clock.expired() == "idle"


def receive(packets):
    pulses = []

    async def run():
        def serve(request):
            payload = json.loads(request.content)
            assert payload["stream"] and payload["stream_options"] == {"include_usage": True}
            data = ": keepalive\n\n" + "".join("data: " + json.dumps(p) + "\n\n" for p in packets) + "data: [DONE]\n\n"
            return httpx.Response(200, text=data)
        async with httpx.AsyncClient(base_url="http://local", transport=httpx.MockTransport(serve)) as client:
            return await completion_stream(client, {}, lambda:pulses.append(1), True)

    return asyncio.run(run()), pulses


def frame(delta, finish=None):
    return {"choices":[{"index":0,"delta":delta,"finish_reason":finish}]}


def test_reassembles_plain_text_without_exposing_reasoning_or_counting_heartbeats():
    usage = {"prompt_tokens":110,"completion_tokens":20}
    result, pulses = receive([frame({"role":"assistant"}), frame({"reasoning_content":"thought"}),
                              frame({"content":"<!doctype html>"}), frame({"content":" test"}, "stop"),
                              {"choices":[],"usage":usage,"timings":{"predicted_per_second":55}}])
    assert result["choices"] == [{"finish_reason":"stop","message":{"role":"assistant","content":"<!doctype html> test"}}]
    assert len(pulses) == 3
    assert result["usage"] == usage and result["timings"]["predicted_per_second"] == 55


def test_tool_arguments_and_parallel_call_indices_survive_chunk_boundaries():
    def t(i, **parts):
        return {"index":i, "type":"function", "function":parts}
    result, _ = receive([
        frame({"tool_calls":[t(0,name="replace_text",arguments='{"path":"a'), t(1,name="submit")]}),
        frame({"tool_calls":[t(1,arguments="{}"),t(0,arguments='"}')]},"tool_calls")
    ])
    calls = result["choices"][0]["message"]["tool_calls"]
    assert [c["function"] for c in calls] == [{"name":"replace_text","arguments":'{"path":"a"}'},
                                              {"name":"submit","arguments":"{}"}]


def test_length_is_preserved_and_early_disconnect_never_completes_a_draft():
    assert receive([frame({"content":"truncated"},"length")])[0]["choices"][0]["finish_reason"] == "length"
    with pytest.raises(ValueError, match="interrompida"):
        receive([frame({"content":"not finished"})])


def test_native_timings_are_reported_during_the_call_and_not_overwritten_by_final_usage():
    updates = []
    async def run():
        def respond(request):
            assert json.loads(request.content)["timings_per_token"] is True
            live = {**frame({"reasoning_content":"private"}), "timings":{"prompt_n":25,"cache_n":10,"predicted_n":2,"predicted_per_second":48}}
            final = {**frame({"content":"ok"}, "stop"), "usage":{"prompt_tokens":35,"completion_tokens":4}}
            return httpx.Response(200, text="".join("data: "+json.dumps(packet)+"\n\n" for packet in (live, final)))
        async def on_usage(stats):
            updates.append({k:v.copy() for k,v in stats.items()})
        async with httpx.AsyncClient(base_url="http://local", transport=httpx.MockTransport(respond)) as client:
            return await completion_stream(client, {}, lambda:None, True, on_usage)
    final = asyncio.run(run())
    assert updates[0]["timings"]["predicted_n"] == 2
    assert "usage" not in updates[0]
    assert updates[1]["usage"]["completion_tokens"] == 4
    assert final["timings"]["predicted_per_second"] == 48
    assert final["choices"][0]["message"]["content"] == "ok"
