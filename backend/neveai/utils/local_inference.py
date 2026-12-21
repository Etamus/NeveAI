"""Request accounting for one loaded llama-server, shared by chat and code tools."""
import hashlib
import json
import logging
import secrets
from contextlib import asynccontextmanager


log = logging.getLogger(__name__)
_key = secrets.token_bytes(32)
_numbers = (
    "temperature", "top_p", "top_k", "min_p", "max_tokens", "frequency_penalty",
    "presence_penalty", "repeat_penalty", "seed", "mirostat", "mirostat_eta",
    "mirostat_tau", "xtc_threshold", "xtc_probability", "dry_multiplier",
    "dry_allowed_length", "dry_base", "thinking_budget_tokens",
)


def _fingerprint(value):
    # Comparable within this backend session without writing prompts or attachment data.
    digest = hashlib.blake2b(key=_key, digest_size=12)
    for part in json.JSONEncoder(ensure_ascii=False, sort_keys=True).iterencode(value):
        digest.update(part.encode("utf-8", "surrogatepass"))
    return digest.hexdigest()


class InferenceSession:
    def __init__(self):
        self.id = secrets.token_hex(6)
        self.pending = 0
        self.epoch = 0
        self.clean = {}


class Request:
    def __init__(self, payload):
        self.payload = payload
        self.metrics = {}
        self.finished = False

    def observe(self, data):
        timings = data.get("timings") or {}
        usage = data.get("usage") or {}
        if not isinstance(timings, dict) or not isinstance(usage, dict):
            return
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
        if type(timings.get("prompt_n")) is int and type(timings.get("cache_n")) is int:
            self.metrics["prompt_tokens"] = timings["prompt_n"] + timings["cache_n"]
        for key, value in (("cache_n", timings.get("cache_n", cached)),
                           ("prompt_tokens", usage.get("prompt_tokens")),
                           ("completion_tokens", usage.get("completion_tokens", timings.get("predicted_n")))):
            if type(value) is int:
                self.metrics[key] = value
        for choice in data.get("choices") or ():
            if choice.get("finish_reason"):
                self.finished = choice["finish_reason"] in ("stop", "length", "tool_calls", "end_turn")
                break


def _diagnose(info, call, record):
    body = call.payload
    opts = body.get("chat_template_kwargs") or {}
    settings = {k: body[k] for k in _numbers if type(body.get(k)) in (int, float)}
    for name in ("reasoning_effort", "reasoning_format", "enable_thinking"):
        value = opts.get(name, body.get(name))
        if value is not None:
            settings[name] = value
    for key in ("stop", "tools", "response_format"):
        if body.get(key):
            settings[key + "_hash"] = _fingerprint(body[key])
    record.update(model=body.get("model"), stream=body.get("stream", False),
                  input_hash=_fingerprint(body.get("messages")), sent=settings,
                  cache_prompt=body.get("cache_prompt", "runtime"))
    for key in ("n_ctx", "n_gpu_layers", "cache_type", "speculative_method",
                "engram_effective_mode", "reasoning_control", "chat_slots"):
        record[key] = getattr(info, key, None)
    log.info("llama.request %s", json.dumps(record, separators=(",", ":")))


@asynccontextmanager
async def inference(info, payload, source="chat", chat_id=None):
    session = getattr(info, "inference", None)
    if session is None:
        info.inference = session = InferenceSession()
    # No await between admission and publication. The manager runs on one event loop.
    parallel = session.pending > 0
    if parallel:
        session.epoch += 1
        session.clean.clear()
    epoch = session.epoch
    scope = (source, chat_id)
    if epoch and (not isinstance(chat_id, str) or not chat_id):
        first = next((m for m in payload.get("messages", ()) if m.get("role") == "user"), None)
        scope = (source, _fingerprint(first))
    cold = parallel or (epoch > 0 and scope not in session.clean)
    call = Request({**payload, "cache_prompt": False} if cold else payload)
    record = dict(load=session.id, request=secrets.token_hex(6), source=source,
                  active=session.pending + 1, epoch=epoch,
                  policy="parallel" if parallel else "refresh" if cold else "normal")
    session.pending += 1
    try:
        if log.isEnabledFor(logging.INFO):
            try:
                _diagnose(info, call, record)
            except Exception:
                log.warning("Unable to build llama.request diagnostics")
        yield call
    except BaseException:
        call.finished = False
        raise
    finally:
        session.pending -= 1
        # An earlier call may have started alone and only later joined a batch.
        shared = parallel or session.epoch != epoch
        if epoch and not shared and call.finished:
            session.clean.pop(scope, None)
            session.clean[scope] = None
            if len(session.clean) > 64:
                session.clean.pop(next(iter(session.clean)))
        log.info("llama.result %s", json.dumps(dict(request=record["request"], shared=shared,
                 finished=call.finished, **call.metrics), separators=(",", ":")))
