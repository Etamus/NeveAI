import asyncio
import json
import logging
from types import SimpleNamespace

import pytest

from neveai.utils.local_inference import inference
from test_stream_unload import Client, Response, load_manager


DONE = {"choices": [{"finish_reason": "stop"}]}


def test_refresh_per_chat_and_purpose_even_when_first_request_outlives_others():
    async def run():
        info = SimpleNamespace()
        payload = {"cache_prompt": True, "messages": [{"role": "user", "content": "test"}]}
        async with inference(info, payload, "chat", "a") as original:
            assert original.payload is payload
            for source in ("chat", "coding", "classifier"):
                async with inference(info, payload, source, "b") as other:
                    assert other.payload["cache_prompt"] is False
                    other.observe(DONE)
            original.observe(DONE)
        for source, chat in [("classifier", "b"), ("compaction", "a"), ("chat", "a"),
                             ("coding", "b"), ("chat", "b")]:
            for expected in (False, True):
                async with inference(info, payload, source, chat) as call:
                    assert call.payload["cache_prompt"] is expected
                    call.observe(DONE)
        assert payload["cache_prompt"] is True
        assert info.inference.pending == 0
    asyncio.run(run())


def test_unconsumed_stream_cancellation_and_refresh_error():
    async def run():
        manager = load_manager()
        info = manager._loaded["local/test"]
        stream = manager._stream_proxy(Client(Response()), {}, "local/test", chat_id="a")
        assert info.inference is None
        await anext(stream)
        async with inference(info, {}, "chat", "b") as call:
            assert not call.payload["cache_prompt"]
            await stream.aclose()
        assert info.inference.pending == 0
        for error in (asyncio.CancelledError, ConnectionError):
            with pytest.raises(error):
                async with inference(info, {}, "chat", "a") as call:
                    assert call.payload["cache_prompt"] is False
                    raise error()
        async with inference(info, {}, "chat", "a") as call:
            assert call.payload["cache_prompt"] is False
            call.observe(DONE)
        async with inference(info, {}, "chat", "a") as call:
            assert "cache_prompt" not in call.payload
        assert info.inference.pending == 0
    asyncio.run(run())


def test_anonymous_requests_and_reload_do_not_share_state():
    async def run():
        info = SimpleNamespace()
        async with inference(info, {}):
            async with inference(info, {}):
                async with inference(SimpleNamespace(), {}) as fresh:
                    assert fresh.payload == {}
        for text, cold in [("a", True), ("b", True), ("a", False)]:
            payload = {"messages": [{"role": "user", "content": text}]}
            async with inference(info, payload) as call:
                assert ("cache_prompt" in call.payload) is cold
                call.observe(DONE)
    asyncio.run(run())


def test_diagnostics_are_correlated_redacted_and_keep_zero_values(caplog):
    caplog.set_level(logging.INFO, logger="neveai.utils.local_inference")
    async def run():
        info = SimpleNamespace(n_ctx=8192)
        for text in ("secret a", "secret a", "secret b"):
            payload = {"model": "local/test", "messages": [{"role": "user", "content": text}],
                       "min_p": 0, "temperature": 0, "seed": 0, "stop": ["secret stop"],
                       "chat_template_kwargs": {"reasoning_effort": "high", "private": "secret"},
                       "response_format": {"type": "json_schema", "schema": {"name": "secret"}}}
            async with inference(info, payload, "chat", "secret chat") as call:
                call.observe({**DONE, "timings": {"cache_n": 0}, "usage": {"completion_tokens": 5}})
    asyncio.run(run())
    assert "secret" not in caplog.text
    rows = [json.loads(m.split(" ", 1)[1]) for m in caplog.messages if m.startswith("llama.")]
    assert rows[0]["input_hash"] == rows[2]["input_hash"] != rows[4]["input_hash"]
    assert rows[0]["request"] == rows[1]["request"] != rows[2]["request"]
    assert rows[1]["cache_n"] == 0 and rows[1]["completion_tokens"] == 5
    settings = rows[0]["sent"]
    assert settings["min_p"] == settings["temperature"] == settings["seed"] == 0
    assert settings["reasoning_effort"] == "high" and "top_k" not in settings
