import math


def _valid_speed(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value <= 100_000


def carry_usage_speed(current: dict, previous: dict | None) -> dict:
    """Keep a measured speed when a newer usage snapshot only supplies counts."""
    speed = current.get("tokens_per_second")
    if _valid_speed(speed):
        return current
    speed = (previous or {}).get("tokens_per_second")
    if _valid_speed(speed):
        return {**current, "tokens_per_second": speed}
    return current


def normalize_usage(usage: dict) -> dict:
    """Normalize local llama.cpp usage statistics."""
    if not usage:
        return {}

    def as_float(value):
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            try:
                return float(value.replace(",", "."))
            except ValueError:
                return None
        return None

    def count(*values):
        for value in values:
            number = as_float(value)
            if number is not None and math.isfinite(number) and number >= 0:
                return int(number)
        return None

    input_tokens = count(usage.get("input_tokens"), usage.get("prompt_tokens"))
    if input_tokens is None:
        # Native timings separate reused KV tokens from newly evaluated input.
        input_tokens = (count(usage.get("prompt_n")) or 0) + (count(usage.get("cache_n")) or 0)
    output_tokens = count(usage.get("output_tokens"), usage.get("completion_tokens"), usage.get("predicted_n")) or 0
    total_tokens = count(usage.get("total_tokens")) or input_tokens + output_tokens

    tokens_per_second = None
    for key in (
        "tokens_per_second",
        "output_tokens_per_second",
        "completion_tokens_per_second",
        "response_tokens_per_second",
        "response_token/s",
        "tokens/s",
        "predicted_per_second",
        "eval_per_second",
    ):
        rate = as_float(usage.get(key))
        if _valid_speed(rate):
            tokens_per_second = rate
            break

    if tokens_per_second is None:
        # A startup packet can report one sampled token and a 0.001 ms placeholder.
        eval_ns = as_float(usage.get("eval_duration"))
        predicted_ms = as_float(usage.get("predicted_ms"))
        for duration_ms, field in ((None if eval_ns is None else eval_ns / 1_000_000, "eval_count"),
                                   (predicted_ms, "predicted_n")):
            if duration_ms is None or not math.isfinite(duration_ms) or duration_ms < 1:
                continue
            generated = count(usage.get(field), output_tokens)
            rate = (generated or 0) / (duration_ms / 1000)
            if _valid_speed(rate):
                tokens_per_second = rate
                break

    result = dict(usage)
    result.pop("tokens_per_second", None)
    result["input_tokens"] = int(input_tokens)
    result["output_tokens"] = int(output_tokens)
    result["total_tokens"] = int(total_tokens)
    if tokens_per_second is not None:
        result["tokens_per_second"] = round(tokens_per_second, 2) or tokens_per_second
    return result
