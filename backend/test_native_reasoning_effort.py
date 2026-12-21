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
from starlette.responses import StreamingResponse


BACKEND = Path(__file__).resolve().parent
QWEN_GUARD = "{%- if reasoning_effort is not none and reasoning_effort not in ('xhigh', 'high', 'low', 'off') -%}"
BONSAI_GUARD = ("{%- set resolved_reasoning_effort = reasoning_effort|default('xhigh') %}"
                "{%- if resolved_reasoning_effort not in ('xhigh', 'medium', 'low') %}")
MESSAGES = [{"role": "user", "content": "Teste"}]
GLIMMER_GUARD = ("{%- set reasoning_effort_map = {'low': 8, 'medium': 32, 'high': 256, 'xhigh': 512} -%}"
                 "Reasoning strength: {{ reasoning_effort_map[reasoning_effort] }} <|start|>assistant to=self")
GLM_GUARD = "[gMASK]<sop>{%- set effective_reasoning_effort = reasoning_effort if reasoning_effort is defined and reasoning_effort in ['low', 'high'] else 'max' -%}"
MISTRAL_GUARD = "{%- if reasoning_effort not in ['none', 'high'] %}[MODEL_SETTINGS]{}[/MODEL_SETTINGS]"


@pytest.fixture
def router():
    # Exercise the real request builder without starting the application's services.
    path = BACKEND / "neveai/routers/llamacpp.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    functions = [f for f in tree.body if isinstance(f, ast.FunctionDef) and
                 f.name in {"_detect_reasoning_control", "_resolve_reasoning_settings", "_strip_image_content"}]
    functions.extend(f for f in tree.body if isinstance(f, ast.AsyncFunctionDef) and
                     f.name in {"generate_chat_completion", "_local_chat_completion"})
    manager = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "LocalModelManager")
    functions.append(next(m for m in manager.body if isinstance(m, ast.AsyncFunctionDef) and m.name == "chat_completion"))
    scope = dict(Optional=Optional, Request=object, StreamingResponse=StreamingResponse,
                 re=re, json=json, log=logging.getLogger(__name__), prioritise_gpu_work=lambda fn: fn)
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
    (GLIMMER_GUARD, "glimmer_effort"),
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
    if expected == "glimmer_effort":
        if mode == "quick":
            budget, options = 1024, {"reasoning_effort": "low"}
        elif not extended:
            options = {"reasoning_effort": "medium"}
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


@pytest.mark.parametrize("endpoint", ["generate_chat_completion", "_local_chat_completion"])
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("settings", [
    {},
    {"min_p": None, "top_k": None, "repeat_penalty": None},
    {"min_p": 0, "top_k": 0, "repeat_penalty": 1, "frequency_penalty": 0, "presence_penalty": 0},
    {"min_p": 0.12, "top_k": 20, "repeat_penalty": 1.15, "frequency_penalty": 0.2, "presence_penalty": 0.4},
])
def test_sampling_settings_distinguish_explicit_values_from_runtime_defaults(router, endpoint, stream, settings):
    model = "local/test"
    client = Mock(get=AsyncMock(return_value=Mock(status_code=200)),
                  post=AsyncMock(return_value=Mock(status_code=200, json=lambda: {})))

    async def stream_proxy(client, payload, model_id):
        yield b"data: [DONE]\n\n"

    class Manager(SimpleNamespace):
        chat_completion = router["chat_completion"]

    manager = Manager(is_model_loaded=lambda _: True, _ports={model: 1},
                      _loaded={model: SimpleNamespace(mmproj_filename=None)},
                      scan_models=lambda: [{"id": model, "filename": "test.gguf"}],
                      _stream_proxy=Mock(side_effect=stream_proxy))
    router.update(model_manager=manager, _get_http_client=lambda _: client,
                  Models=SimpleNamespace(get_model_by_id=lambda _: None),
                  get_effective_model_params=lambda _, defaults: defaults,
                  _messages_have_images=lambda _: False)
    body = {"model": model, "messages": MESSAGES, "stream": stream, **settings}
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace())))
    args = (request, body) if endpoint == "generate_chat_completion" else (body,)
    asyncio.run(router[endpoint](*args))
    payload = manager._stream_proxy.call_args.args[1] if stream else client.post.call_args.kwargs["json"]
    for key in ("min_p", "top_k", "repeat_penalty"):
        if settings.get(key) is None:
            assert key not in payload
        else:
            assert payload[key] == settings[key]
    for key in ("frequency_penalty", "presence_penalty"):
        assert payload[key] == settings.get(key, 0)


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


@pytest.mark.parametrize("context,limits", [
    (8192, (4096, 4096, 4096)), (16384, (8192, 8192, 8192)),
    (32768, (8192, 16384, 16384)), (65536, (8192, 32768, 32768)),
    (131072, (8192, 32768, 65536)), (262144, (8192, 32768, 131072)),
    (524288, (8192, 32768, 131072)),
])
def test_reserved_context_limits_budget_not_effort(router, context, limits):
    resolve = router["_resolve_reasoning_settings"]
    levels = [(True, False, False), (True, True, False), (True, False, True)]
    for model in ("qwen4_effort", "bonsai_effort", "inkling_effort", "glm_effort", "mistral_effort", "glimmer_effort", "effort", "budget", "toggle"):
        for level, budget in zip(levels, limits):
            baseline = resolve(model, "reasoning", *level)
            assert resolve(model, "reasoning", *level, reserved_context=context) == (baseline[0], budget, baseline[2])
        for mode in ("quick", "reasoning"):
            assert resolve(model, mode, False, reserved_context=context) == resolve(model, mode, False)


@pytest.mark.parametrize("pattern,qwen", [("Qwen4*00001-of-*.gguf", True), ("Ternary-Bonsai-2.5-27B-Q2_0-mtp.gguf", False),
                                         ("Muse-Glimmer-1.5-*.gguf", None)])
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
    if qwen is None:
        control = router["_detect_reasoning_control"]("renamed.gguf", {"chat_template": template})
        assert control == "glimmer_effort"
        render = _compile_jinja_template(template).render
        for level, strength in enumerate([8, 32, 256, 512, 512]):
            off, _, effort = router["_resolve_reasoning_settings"](
                control, "quick" if level == 0 else "reasoning", level >= 2, level == 3, level == 4)
            assert not off
            prompt = render(messages=MESSAGES, add_generation_prompt=True, reasoning_effort=effort)
            assert f"Reasoning strength: {strength}." in prompt
        return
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
