"""Chat meter snapshot for one Terminal inference, independent of the task budget."""
from neveai.utils.response import normalize_usage


def project_call_usage(reply: dict, tokenized_prompt: int, context_window: int) -> dict:
    raw = {}
    for key in ("timings", "usage"):
        if isinstance(reply.get(key), dict):
            raw.update(reply[key])
    if not any(raw.get(key) is not None for key in ("input_tokens", "prompt_tokens", "prompt_n", "cache_n")):
        raw["prompt_tokens"] = tokenized_prompt
    usage = normalize_usage(raw)
    if not usage.get("input_tokens") and tokenized_prompt:
        usage.update(input_tokens=tokenized_prompt, total_tokens=tokenized_prompt + usage["output_tokens"])
    return {
        **{key: usage[key] for key in ("input_tokens", "output_tokens", "total_tokens", "tokens_per_second") if key in usage},
        "context_window": context_window,
    }
