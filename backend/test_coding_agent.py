import asyncio
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock
import httpx
import pytest

from neveai.utils import coding_agent as agent


def test_review_does_not_intercept_dedicated_tools():
    assert agent.eligible({"files":[{}],"continue_response":True}, {})
    for key in ("tool_servers","tool_ids","skill_ids","terminal_id"):
        assert not agent.eligible({key:["web"]}, {})
    for integration in agent.INTEGRATIONS:
        assert not agent.eligible({}, {integration: True})


@pytest.mark.parametrize("enabled", [True, False])
def test_review_always_keeps_normal_generation_and_ignores_old_target(enabled):
    form = {"messages":[{"role":"assistant","content":'<details type="reasoning">hidden</details>text\n```js\nold()\n```'},
                        {"role":"user","content":[{"type":"text","text":"Faça também isso"}]}],
            "params":{"reasoning":enabled},"stream":True}
    before = json.dumps(form)
    metadata = {}
    asyncio.run(agent.configure_review(form, metadata, {"language":"pt-BR","target":{"source":"old()"}}, "local/q","user"))
    assert json.dumps(form) == before
    assert metadata == {"coding_language":"pt-BR","coding_review":{"runtime_id":"local/q",
        "instruction":"Faça também isso","project_context":[{"role":"assistant","text":"text\n[code]"}]}}


@pytest.mark.skipif(not os.getenv("NEVE_TEST_CODING_PORT"), reason="Requires idle Qwen4")
def test_live_python_program_edit_without_executing_user_code(monkeypatch):
    import ast
    import httpx
    from neveai.utils import artifact_edit
    port = int(os.environ["NEVE_TEST_CODING_PORT"])
    base = f"http://127.0.0.1:{port}"
    slots = httpx.get(base + "/slots").json()
    assert slots and not any(slot["is_processing"] for slot in slots)
    model = httpx.get(base + "/v1/models").json()["data"][0]["id"]
    manager = SimpleNamespace(_ports={model:port}, _loaded={model:SimpleNamespace(n_ctx=slots[0]["n_ctx"])},
                              is_model_loaded=lambda _:True, get_reasoning_control=AsyncMock(return_value="qwen4_effort"))
    monkeypatch.setitem(sys.modules, "neveai.routers.llamacpp", SimpleNamespace(model_manager=manager))
    monkeypatch.setitem(sys.modules, "neveai.socket.main", SimpleNamespace(get_event_emitter=lambda _:AsyncMock()))
    saved = []
    def save(data, *args, **kwargs):
        saved.append(data)
        return {"id":"test","url":"/test"}
    monkeypatch.setattr(artifact_edit, "save_output", save)
    target = {"name":"maths.py","source":"def soma(a,b):\n    return a - b\n","project_context":[],
              "instruction":"Crie uma função soma(a,b) que devolva a soma dos argumentos."}
    revised, usage = asyncio.run(asyncio.wait_for(artifact_edit.edit_completion(
        SimpleNamespace(headers={}), {"artifact_edit":target},
        {"chat_id":"local:math","message_id":"test","coding_language":"pt-BR"}, model,"test",True,reviewing=True),180))
    assert not saved and usage["coding_inference_call"] >= 3
    function = ast.parse(revised).body[0]
    assert function.name == "soma"
    assert ast.unparse(function.body[-1]) == "return a + b"


@pytest.mark.skipif(not os.getenv("NEVE_TEST_CODING_PORT"), reason="Requires idle Qwen4")
def test_live_counter_revision_is_exercised_in_chromium(monkeypatch):
    import httpx
    import subprocess
    from pathlib import Path
    from neveai.utils import artifact_edit
    port = int(os.environ["NEVE_TEST_CODING_PORT"])
    base = f"http://127.0.0.1:{port}"
    slots = httpx.get(base + "/slots").json()
    assert slots and not any(slot["is_processing"] for slot in slots)
    model = httpx.get(base + "/v1/models").json()["data"][0]["id"]
    manager = SimpleNamespace(_ports={model:port}, _loaded={model:SimpleNamespace(n_ctx=slots[0]["n_ctx"])},
                              is_model_loaded=lambda _:True, get_reasoning_control=AsyncMock(return_value="qwen4_effort"))
    monkeypatch.setitem(sys.modules, "neveai.routers.llamacpp", SimpleNamespace(model_manager=manager))
    monkeypatch.setitem(sys.modules, "neveai.socket.main", SimpleNamespace(get_event_emitter=lambda _:AsyncMock()))
    monkeypatch.setattr(artifact_edit, "screenshot_reference", lambda *_: None)
    saved = []
    def save(data, *args, **kwargs):
        saved.append(data)
        return {"id":"test","url":"/test"}
    monkeypatch.setattr(artifact_edit, "save_output", save)
    source = """<!doctype html><html><body><button id="add">Adicionar</button>
<output id="count">0</output><script>
let total=0;
function adicionar(){total -= 1; document.getElementById('count').textContent=total;}
document.getElementById('add').onclick=adicionar;
</script></body></html>"""
    target = {"name":"counter.html","source":source,"mode":"edit","project_context":[],
              "instruction":"Corrija o botão Adicionar: ele diminui o contador em vez de somar 1 por clique. Após dois cliques deve mostrar 2."}
    from neveai.utils.generated_code_review import review_generated_code
    part = {"type":"output_text","text":"```html counter.html\n" + source + "\n```"}
    metadata = {"chat_id":"local:counter","message_id":"test","coding_language":"pt-BR"}
    asyncio.run(agent.configure_review({"messages":[{"role":"user","content":target["instruction"]}]},metadata,{},model,"test"))
    usage, changed = asyncio.run(asyncio.wait_for(review_generated_code(
        SimpleNamespace(headers={}), metadata,"test",[{"type":"message","role":"assistant","content":[part]}],"stop"),180))
    assert changed and not saved and usage["coding_inference_call"] >= 3
    corrected = part["text"].split("\n",1)[1].rsplit("\n",1)[0].encode()
    subprocess.run([str(artifact_edit.node_executable()), "--input-type=module", "-e", """
        import {runBrowserCheck} from './browser-check.mjs';
        let source=''; for await(const chunk of process.stdin) source+=chunk;
        const result=await runBrowserCheck(source,{checks:[
            {selector:'#count',assert:'text',value:'0'},
            {selector:'#add',action:'click'},{selector:'#count',assert:'text',value:'1'},
            {selector:'#add',action:'click'},{selector:'#count',assert:'text',value:'2'}
        ]});
        if(result.status!=='passed') throw Error(JSON.stringify(result.failedChecks));
    """], cwd=Path(__file__).parent/"project_agent",input=corrected,check=True,timeout=40)
    # Re-run the same request on a correct answer. No draft or patch should be generated.
    previous = part["text"]
    fresh = {"chat_id":"local:counter","message_id":"next","coding_language":"pt-BR",
             "coding_review":metadata["coding_review"]}
    usage, changed = asyncio.run(asyncio.wait_for(review_generated_code(
        SimpleNamespace(headers={}), fresh,"test",[{"type":"message","role":"assistant","content":[part]}],"stop"),180))
    assert not changed and part["text"] == previous and usage["coding_inference_call"] == 1
