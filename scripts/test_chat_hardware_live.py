"""Opt-in smoke test: two real llama streams, plus Stop on a queued temporary chat."""
import asyncio
import json
import sys
import time

import httpx


async def main(model):
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8080", timeout=180, trust_env=False) as client:
        async def api(method, route, **kwargs):
            response = await client.request(method, route, **kwargs)
            response.raise_for_status()
            return response.json()

        async def idle():
            return not (await api("GET", "/api/tasks"))["tasks"] and not (await api("GET", "/llamacpp/media-state"))["busy"]

        assert await idle() and not (await api("GET", "/llamacpp/media-state"))["loaded_models"], "Requires an idle, unloaded backend"
        started = asyncio.Event()
        end = {}
        def payload(n_ctx):
            return {"model": model, "messages": [{"role": "user", "content":
                "Count from one to two hundred in English." if n_ctx == 2048 else "Say hello."}],
                "stream": True, "local_load_profile": {"n_ctx": n_ctx, "mmproj_filename": "", "cache_type": "q8_0"},
                "params": {"max_tokens": 240 if n_ctx == 2048 else 24, "no_think": True}}

        async def stream(n_ctx, *, long=False, on_first=None):
            text = ""
            done = False
            first = None
            body = payload(n_ctx)
            if long:
                body["messages"] = payload(2048)["messages"]
                body["params"]["max_tokens"] = 320
            async with client.stream("POST", "/api/chat/completions", json=body) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if line == "data: [DONE]":
                        done = True
                    elif line.startswith("data: "):
                        event = json.loads(line[6:])
                        for choice in event.get("choices", []):
                            delta = choice.get("delta", {})
                            piece = delta.get("content") or delta.get("reasoning_content")
                            if piece:
                                text += piece
                                if first is None:
                                    first = time.monotonic()
                                    if n_ctx == 2048:
                                        started.set()
                                    if on_first:
                                        on_first.set()
            assert text and done and "[Error:" not in text, (n_ctx, repr(text[:80]), done)
            end[n_ctx] = time.monotonic()
            return first

        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(stream(2048))
                await asyncio.wait_for(started.wait(), 90)
                cancelled = await api("POST", "/api/chat/completions", json={
                    **payload(8192), "session_id": "hardware-smoke", "chat_id": "local:hardware-smoke", "id": "cancelled"})
                await api("POST", "/api/tasks/stop/" + cancelled["task_id"])
                assert 2048 not in end, "First stream must still be active for the overlap test"
                following = group.create_task(stream(3072))
            assert following.result() >= end[2048], "Profile was switched before the first stream finished"
            loaded = (await api("GET", "/llamacpp/media-state"))["loaded_models"]
            assert len(loaded) == 1 and loaded[0]["n_ctx"] == 3072
            print("PASS: two complete real SSE streams; queued temporary chat stopped; requested context applied in order")
            first_token = asyncio.Event()
            async with asyncio.TaskGroup() as group:
                primary = group.create_task(stream(3072, long=True, on_first=first_token))
                await asyncio.wait_for(first_token.wait(), 60)
                await stream(3072)
                overlapped = not primary.done()
            print("Same loaded profile: both completed; second finished while first was running:", overlapped)
        finally:
            loaded = (await api("GET", "/llamacpp/media-state"))["loaded_models"]
            if await idle() and len(loaded) == 1 and loaded[0]["id"] == model:
                await api("POST", "/llamacpp/models/unload", json={"model_id": model})


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
