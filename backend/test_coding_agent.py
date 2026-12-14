import asyncio
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest

from neveai.utils import coding_agent as agent


def test_dispatch_never_competes_with_attachments_or_tools():
    assert agent.eligible({}, {})
    assert agent.eligible({"parent_message": {}}, {"stable_diffusion_quality": "a"})
    for form in ({"files": [{}]}, {"parent_message": {"files": [{}]}}, {"tool_servers": [{}]},
                 {"tool_ids": ["web"]}, {"continue_response": True}):
        assert not agent.eligible(form, {})
    for integration in ("web_search", "file_generation", "video_generation", "artifact_edit", "guided_learning"):
        assert not agent.eligible({}, {integration: True})


def test_creation_leaves_normal_model_prompt_parameters_and_stream_untouched():
    form = {"stream":True, "model":"local/q", "messages":[{"role":"user","content":"Make a game"}],
            "params":{"temperature":0.7, "reasoning_extended":True}, "features":{"web_search":False}}
    original = json.dumps(form)
    metadata = {}
    assert not agent.configure_coding_route(form, metadata, {"mode":"create", "instruction":"Make a game"}, "pt-BR", "local/q")
    assert json.dumps(form) == original
    assert metadata == {"coding_language":"pt-BR", "coding_review":{
        "runtime_id":"local/q", "instruction":"Make a game", "project_context":[]}}


@pytest.mark.parametrize("source_in_recent_history", [True, False])
def test_failed_edit_routes_once_to_normal_generation_then_reviews_its_answer(monkeypatch, source_in_recent_history):
    from neveai.utils import generated_code_review as review

    target = {"mode":"edit", "name":"game.js", "source":"let n = 1;", "instruction":"Make it 2",
              "preview_target":"js/game.js", "preview_entry":"index.html", "preview_files":[
                  {"path":"js/game.js", "content":"let n = 1;"}, {"path":"index.html", "content":"<script src=js/game.js></script>"}
              ]}
    original = {"role":"user", "content":target["instruction"]}
    previous = {"role":"assistant", "content":target["source"] if source_in_recent_history else "Arquivo editado."}
    form = {"messages":[previous, original], "params":{"temperature":0.75}, "features":{}}
    meta = {"coding_language":"pt-BR", "features":{}}
    verification = {"checks":[{"selector":"#output", "assert":"text", "value":"2"}]}
    async def failed(_request, _form, metadata, *_args):
        metadata["coding_retry_test"] = verification
        raise agent.EditError("edit rejected")
    attempted = AsyncMock(side_effect=failed)
    status = AsyncMock()
    monkeypatch.setattr(agent, "edit_completion", attempted)
    monkeypatch.setattr(agent, "emit_coding_step", status)
    req = SimpleNamespace(headers={})
    assert asyncio.run(agent.run_routed_edit(req, form, meta, target, "local/q", "owner", True)) is None
    attempted.assert_awaited_once()
    assert attempted.await_args.args[1]["artifact_edit"] == target
    assert "artifact_edit" not in form and not form["features"] and not meta["features"]
    assert form["params"] == {"temperature":0.75}
    assert original["content"] == "Make it 2"
    prompt = form["messages"][-1]["content"]
    assert prompt.startswith("Make it 2") and "game.js" in prompt
    assert (target["source"] in prompt) is not source_in_recent_history
    status.assert_awaited_once()
    assert status.await_args.kwargs["coding_phase"] == "fallback"
    assert "A edição não foi concluída." in status.await_args.args[1]

    checked = AsyncMock(return_value=("let n = 2;\n", None))
    monkeypatch.setattr(review, "edit_completion", checked)
    draft = {"type":"output_text", "text":"Pronto.\n```js game.js\nlet n = 3;\n```"}
    output = [{"type":"message", "role":"assistant", "content":[draft]}]
    assert asyncio.run(review.review_generated_code(req, meta, "owner", output, "stop")) == (None, True)
    checked.assert_awaited_once()
    assert checked.await_args.kwargs["reviewing"] is True
    revised = checked.await_args.args[1]["artifact_edit"]
    assert revised["preview_entry"] == "index.html" and revised["preview_target"] == "js/game.js"
    assert revised["recovery_review"] and revised["verification"] == verification
    assert revised["preview_files"][0]["content"] == "let n = 3;\n"
    assert draft["text"] == "Pronto.\n```js game.js\nlet n = 2;\n```"


def test_successful_or_cancelled_edits_do_not_start_normal_generation(monkeypatch):
    target = {"mode":"edit", "name":"game.js", "source":"let n=1;", "instruction":"Make it 2"}
    form = {"messages":[{"role":"user", "content":"Make it 2"}], "features":{}}
    meta = {}
    completed = AsyncMock(return_value={"choices":[]})
    monkeypatch.setattr(agent, "edit_completion", completed)
    assert asyncio.run(agent.run_routed_edit(None, form, meta, target, "local/q", "owner", True)) == {"choices":[]}
    assert form["features"] == {"artifact_edit":True} and "coding_review" not in meta

    stopped = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(agent, "edit_completion", stopped)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(agent.run_routed_edit(None, {}, {}, target, "local/q", "owner", True))


def test_loads_regression_checks_only_from_owned_saved_revision(monkeypatch, tmp_path):
    checks = [{"checks": [{"selector": "#result", "assert": "text", "value": "ready"}]}]
    source = "<output id=result>ready</output>"
    path = tmp_path / "revision.html"
    path.write_text(source, encoding="utf-8")
    file = SimpleNamespace(filename=path.name, path=str(path), meta={"chat_id": "chat", "source": "artifact-edit",
                                                                        "coding_regressions": checks})
    monkeypatch.setitem(sys.modules, "neveai.config", SimpleNamespace(UPLOAD_DIR=tmp_path))
    monkeypatch.setitem(sys.modules, "neveai.models.files", SimpleNamespace(Files=SimpleNamespace(
        get_file_by_id_and_user_id=lambda file_id, user: file if (file_id, user) == ("id", "owner") else None)))
    assert agent.load_revision({"name": path.name, "source": source, "regression_checks": checks}, "owner", "chat") == {
        "name": path.name, "source": source}
    assert agent.load_revision({"file_id": "id"}, "owner", "chat")["regression_checks"] == checks
    for user, chat in [("other", "chat"), ("owner", "another")]:
        with pytest.raises(agent.EditError):
            agent.load_revision({"file_id": "id"}, user, chat)


def test_a_failed_revision_with_saved_checks_does_not_fall_back_to_an_untested_draft(monkeypatch):
    checked = AsyncMock(side_effect=agent.EditError("saved test failed"))
    monkeypatch.setattr(agent, "edit_completion", checked)
    form = {"messages": [{"role": "user", "content": "Edit the file"}]}
    metadata = {}
    with pytest.raises(agent.EditError, match="saved test failed"):
        asyncio.run(agent.run_routed_edit(None, form, metadata, {"regression_checks": [{}]}, "local", "owner", True))
    assert "coding_review" not in metadata and form["messages"][0]["content"] == "Edit the file"


def test_dispatch_distinguishes_create_edit_and_chat_with_the_same_existing_code(monkeypatch):
    manager = SimpleNamespace(_ports={"local/q": 8281}, is_model_loaded=lambda _: True,
                              get_reasoning_control=AsyncMock(return_value="qwen4_effort"))
    monkeypatch.setitem(sys.modules, "neveai.routers.llamacpp", SimpleNamespace(model_manager=manager))
    responses = iter(["chat", "edit", "create", "edit"])
    requests = []

    class HTTP:
        def __init__(self, **_opts):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def post(self, _url, *, json):
            requests.append(json)
            status = next(responses)
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"choices": [
                {"finish_reason": "stop", "message": {"content": '{"route":"' + status + '"}'}}]})

    monkeypatch.setattr(agent.httpx, "AsyncClient", HTTP)
    target = {"name": "index.html", "source": "<p>Existing secret source</p>"}
    history = [{"role": "user", "content": "Make a stopwatch"},
               {"role": "assistant", "content": "```html\nprivate source\n```"}]

    def submit(text, hint):
        return asyncio.run(agent.route_coding({"messages": [*history, {"role": "user", "content": text}]},
                                              {"target": hint}, "local/q", "u", "c"))

    assert submit("Explain how it counts", target) is None
    revision = submit("Make it blue", target)
    assert revision["mode"] == "edit" and revision["source"] == target["source"]
    assert revision["project_context"][0]["text"] == "Make a stopwatch"
    new = submit("Create a completely new Tetris game", target)
    assert new["mode"] == "create" and not new["source"]
    assert submit("Change it", None) is None
    classifier = json.dumps(requests)
    assert "Existing secret" not in classifier and "private source" not in classifier


def test_revision_guidance_keeps_the_proposed_code_but_not_hidden_reasoning():
    suggestions = "Use this callback:\n```js\nbutton.onclick = resume;\n```"
    thoughts = '<details type="reasoning">\n```js\nprivate();\n```\n</details>\n'
    assert agent.revision_guidance(thoughts + suggestions, "<html></html>") == suggestions
    assert not agent.revision_guidance("```html\n<html>Complete draft</html>\n```", "<html></html>")
    assert not agent.revision_guidance("```js\nbutton.onclick = resume;\n```", "button.onclick = resume;")


@pytest.mark.skipif(not os.getenv("NEVE_TEST_CODING_PORT"), reason="Requires an idle local llama.cpp on the given port")
def test_live_local_route_does_not_confuse_existing_artifact_with_intent(monkeypatch):
    import httpx
    port = int(os.environ["NEVE_TEST_CODING_PORT"])
    base = f"http://127.0.0.1:{port}"
    assert all(not slot["is_processing"] for slot in httpx.get(base + "/slots").json())
    model = httpx.get(base + "/v1/models").json()["data"][0]["id"]
    assert "Qwen4" in model
    manager = SimpleNamespace(_ports={model: port}, is_model_loaded=lambda _: True,
                              get_reasoning_control=AsyncMock(return_value="qwen4_effort"))
    monkeypatch.setitem(sys.modules, "neveai.routers.llamacpp", SimpleNamespace(model_manager=manager))
    target = {"name": "Faroeste 3D.html", "source": "<p>Existing game</p>"}
    history = [{"role": "user", "content": "Faça um jogo de faroeste em Three.js"}]
    async def run_cases():
        for prompt, expected in (
            ("Bom dia! Tudo bem?", None),
            ("Por que o cavalo se afasta do personagem? Só me explique.", None),
            ("Reescreva meu currículo para uma vaga de programador.", None),
            ("Crie um programa Python para copiar arquivos.", None),
            ("Quando eu subo no cavalo, eu passo a controlar meu cavalo enquanto meu personagem fica parado, corrija, eu devo subir no cavalo", "edit"),
            ("Crie um jogo novo de labirinto em HTML e Three.js, independente do faroeste.", "create"),
        ):
            result = await agent.route_coding({"messages": [*history, {"role": "user", "content": prompt}]},
                                              {"target": target}, model, "u", "c")
            assert (result and result["mode"]) == expected, prompt
    asyncio.run(run_cases())
