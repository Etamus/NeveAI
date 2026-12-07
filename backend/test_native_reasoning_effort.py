import ast
import asyncio
import json
import logging
import re
import struct
from pathlib import Path
from types import SimpleNamespace
from typing import Optional
from unittest.mock import AsyncMock, Mock

import pytest


BACKEND = Path(__file__).resolve().parent
QWEN_GUARD = "{%- if reasoning_effort is not none and reasoning_effort not in ('xhigh', 'high', 'low', 'off') -%}"
BONSAI_GUARD = ("{%- set resolved_reasoning_effort = reasoning_effort|default('xhigh') %}"
                "{%- if resolved_reasoning_effort not in ('xhigh', 'medium', 'low') %}")
MESSAGES = [{"role": "user", "content": "Teste"}]
GLM_GUARD = "[gMASK]<sop>{%- set effective_reasoning_effort = reasoning_effort if reasoning_effort is defined and reasoning_effort in ['low', 'high'] else 'max' -%}"
MISTRAL_GUARD = "{%- if reasoning_effort not in ['none', 'high'] %}[MODEL_SETTINGS]{}[/MODEL_SETTINGS]"


@pytest.fixture
def router():
    # Exercise the real request builder without starting the application's services.
    path = BACKEND / "neveai/routers/llamacpp.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    functions = [f for f in tree.body if isinstance(f, ast.FunctionDef) and
                 f.name in {"_detect_reasoning_control", "_resolve_reasoning_settings", "_strip_image_content"}]
    manager = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "LocalModelManager")
    functions.append(next(m for m in manager.body if isinstance(m, ast.AsyncFunctionDef) and m.name == "chat_completion"))
    scope = dict(Optional=Optional, re=re, json=json, log=logging.getLogger(__name__), prioritise_gpu_work=lambda fn: fn)
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(path), "exec"), scope)
    return scope


@pytest.mark.parametrize("mode,extended,extra,maximum,budget,options", [
    ("quick", False, False, False, None, {"enable_thinking": False}),
    ("reasoning", False, False, False, 2048, {"reasoning_effort": "low"}),
    ("reasoning", True, False, False, 8192, {"reasoning_effort": "high"}),
    ("reasoning", True, True, False, 32768, {"reasoning_effort": "xhigh"}),
    ("reasoning", True, False, True, 131072, {"reasoning_effort": "xhigh"}),
    ("reasoning", None, False, False, None, None),
])
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("guard,expected", [
    ("enable_thinking " + QWEN_GUARD, "qwen4_effort"), ("enable_thinking " + BONSAI_GUARD, "bonsai_effort"),
    (GLM_GUARD, "glm_effort"), (MISTRAL_GUARD, "mistral_effort"),
])
def test_native_request(router, mode, extended, extra, maximum, budget, options, stream, guard, expected):
    control = router["_detect_reasoning_control"]("renamed.gguf", {"chat_template": guard})
    assert control == expected
    if expected == "bonsai_effort" and options == {"reasoning_effort": "high"}:
        options = {"reasoning_effort": "medium"}
    if expected == "mistral_effort":
        options = {"reasoning_effort": "none" if mode == "quick" else "high"}
    if expected == "glm_effort" and mode == "quick":
        budget, options = 1024, {"reasoning_effort": "low"}
    if expected == "glm_effort" and (extra or maximum):
        options = {"reasoning_effort": "max"}
    quick, limit, effort = router["_resolve_reasoning_settings"](control, mode, extended, extra, maximum)
    client = Mock(get=AsyncMock(return_value=Mock(status_code=200)),
                  post=AsyncMock(return_value=Mock(status_code=200, json=lambda: {})))
    router["_get_http_client"] = lambda port: client
    manager = SimpleNamespace(is_model_loaded=lambda _: True, _ports={"m": 1},
                              _loaded={"m": SimpleNamespace(reasoning_control=control, mmproj_filename=None)},
                              _stream_proxy=Mock())
    asyncio.run(router["chat_completion"](manager, "m", MESSAGES, stream=stream, no_think=quick,
                                          thinking_budget_tokens=limit, reasoning_effort=effort))
    payload = manager._stream_proxy.call_args.args[1] if stream else client.post.call_args.kwargs["json"]
    assert payload.get("chat_template_kwargs") == options
    assert payload.get("thinking_budget_tokens") == budget
    assert "reasoning_effort" not in payload


def test_unrelated_templates_keep_their_controls(router):
    detect = router["_detect_reasoning_control"]
    assert detect("Qwen4.gguf", {"chat_template": "enable_thinking"}) == "toggle"
    assert detect("unrelated.gguf", {}) == "unknown"
    assert detect("gpt-oss.gguf", {}) == "effort"
    assert detect("renamed.gguf", {"chat_template": "<|content_thinking|> <|message_system|> emit_thinking_effort reasoning_effort"}) == "inkling_effort"


@pytest.mark.parametrize("control,effort", [("inkling_effort", "max"), ("effort", "high"),
                                             ("toggle", None), ("budget", None), ("unknown", None)])
def test_maximum_other_controls(router, control, effort):
    assert router["_resolve_reasoning_settings"](control, "reasoning", True, False, True) == (False, 131072, effort)


@pytest.mark.parametrize("control,efforts,instant", [
    ("effort", ("low", "medium", "high", "high", "high"), 1024),
    ("budget", (None,) * 5, 1024),
    ("inkling_effort", ("none", "medium", "high", "max", "max"), None),
])
def test_five_efforts_and_budgets(router, control, efforts, instant):
    levels = [("quick", False, False, False), ("reasoning", False, False, False),
              ("reasoning", True, False, False), ("reasoning", True, True, False),
              ("reasoning", True, False, True)]
    for level, limit, effort in zip(levels, (instant, 2048, 8192, 32768, 131072), efforts):
        assert router["_resolve_reasoning_settings"](control, *level)[1:] == (limit, effort)


@pytest.mark.parametrize("pattern,qwen", [("Qwen4*00001-of-*.gguf", True), ("Ternary-Bonsai-2.5-27B-Q2_0-mtp.gguf", False)])
def test_installed_templates(router, pattern, qwen):
    from jinja2 import TemplateError
    from transformers.utils.chat_template_utils import _compile_jinja_template

    model = next((BACKEND.parent / "models").glob(pattern), None)
    if model is None:
        pytest.skip("Optional local GGUF not installed")
    with model.open("rb") as f:
        header = f.read(32 << 20)
    key = b"tokenizer.chat_template"
    marker = struct.pack("<Q", len(key)) + key + struct.pack("<I", 8)
    offset = header.index(marker) + len(marker)
    size, = struct.unpack_from("<Q", header, offset)
    template = header[offset + 8:offset + 8 + size].decode()
    assert router["_detect_reasoning_control"](model.name, {"chat_template": template}) == ("qwen4_effort" if qwen else "bonsai_effort")
    render = _compile_jinja_template(template).render
    prompts = [render(messages=MESSAGES, add_generation_prompt=True, reasoning_effort=effort)
               for effort in ("low", "high" if qwen else "medium", "xhigh")]
    assert len(set(prompts)) == 3
    if qwen:
        for prompt, effort in zip(prompts, ("low", "high", "xhigh")):
            assert f"Reasoning effort is set to {effort}." in prompt
    else:
        with pytest.raises(TemplateError, match="Unexpected reasoning effort"):
            render(messages=MESSAGES, add_generation_prompt=True, reasoning_effort="high")
