"""Consume local llama.cpp deltas privately; Pi receives only a completed turn."""
import json
from time import monotonic


class AgentContextLimit(ValueError):
    pass


def is_context_limit(detail):
    if isinstance(detail, dict) and detail.get("type") == "exceed_context_size_error":
        return True
    message = str(detail.get("message", "") if isinstance(detail, dict) else detail).lower()
    return ("exceed_context_size_error" in message or "context size has been exceeded" in message
            or "exceeds the available context size" in message)


class TaskClock:
    def __init__(self, idle, maximum, now=monotonic):
        self.now = now
        self.idle = idle
        self.last = now()
        self.end = self.last + maximum

    def progress(self):
        self.last = self.now()

    def expired(self):
        current = self.now()
        if current >= self.end:
            return "total"
        if current - self.last >= self.idle:
            return "idle"
        return None


async def completion_stream(client, payload, progress, pt, on_usage=None):
    invalid = "A resposta do modelo local foi interrompida ou é inválida." if pt else "Incomplete or invalid local model response."
    text, calls, legacy = [], {}, {}
    result, finished, size = {}, None, 0
    async with client.stream("POST", "/v1/chat/completions",
                             json={**payload, "stream": True, "timings_per_token": True,
                                   "stream_options": {"include_usage": True}}) as reply:
        if reply.status_code == 400:
            await reply.aread()
            if is_context_limit(reply.text):
                raise AgentContextLimit(invalid)
        reply.raise_for_status()
        async for line in reply.aiter_lines():
            if not line.startswith("data:"):
                continue
            packet = line[5:].strip()
            if packet == "[DONE]":
                break
            data = json.loads(packet)
            if data.get("error"):
                if is_context_limit(data["error"]):
                    raise AgentContextLimit(invalid)
                raise ValueError(invalid)
            changed_usage = False
            for key in ("usage", "timings"):
                if isinstance(data.get(key), dict):
                    result.setdefault(key, {}).update(data[key])
                    changed_usage = True
            if changed_usage and on_usage:
                await on_usage(result)
            for choice in data.get("choices") or ():
                if choice.get("index", 0) != 0:
                    continue
                delta = choice.get("delta") or {}
                chunks = [delta.get("reasoning_content"), delta.get("reasoning"), delta.get("content")]
                if delta.get("content"):
                    text.append(delta["content"])
                for entry in delta.get("tool_calls") or ():
                    idx = entry.get("index", 0)
                    if type(idx) is not int or not 0 <= idx < 12:
                        raise ValueError(invalid)
                    call = calls.setdefault(idx, {"name": [], "arguments": []})
                    for key in ("name", "arguments"):
                        part = (entry.get("function") or {}).get(key)
                        if part:
                            call[key].append(part)
                            chunks.append(part)
                for key in ("name","arguments"):
                    part = (delta.get("function_call") or {}).get(key)
                    if part:
                        legacy.setdefault(key, []).append(part)
                        chunks.append(part)
                if any(chunks):
                    size += sum(len(s) for s in chunks if s)
                    if size > 2 * 1024 * 1024:
                        raise ValueError(invalid)
                    progress()
                if choice.get("finish_reason"):
                    finished = choice["finish_reason"]
    if finished == "context_limit":
        raise AgentContextLimit(invalid)
    if finished not in {"stop","tool_calls","function_call","length"}:
        raise ValueError(invalid)
    message = {"role": "assistant", "content": "".join(text)}
    if calls:
        message["tool_calls"] = [{"type":"function","function":{k:"".join(v) for k,v in calls[i].items()}}
                                 for i in sorted(calls)]
    if legacy:
        message["function_call"] = {k:"".join(v) for k,v in legacy.items()}
    result["choices"] = [{"message":message, "finish_reason":finished}]
    return result
