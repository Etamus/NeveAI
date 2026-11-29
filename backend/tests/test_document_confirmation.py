"""Confirmation routing with isolated file records. Optional inference uses the already-loaded local Qwen."""
import ast
import asyncio
import copy
import json
import logging
import os
import re
import unicodedata
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from neveai.utils import sap_session_repair as sap
from neveai.utils.document_edit_planner import propose_document_edits
from neveai.utils.document_edits import apply_document_edits, inspect_document_path
from neveai.utils.macro_workbooks import macro_action


FIRST = 'Apenas proponha substituir "Rascunho" por "Aprovado" no TXT e pergunte se quero a copia. Nao edite ainda.'
CONFIRM = "Pode fazer isso ent\u00e3o"
SEMANTIC = "\u00c9 essa ideia mesmo, pode seguir"
LEGACY = ("Para melhorar a macro, podemos começar revisando uma das rotinas listadas, como "
          "`functionLogonSAP` para a conexão ou `changeStockUSE` para o estoque. Uma sugestão é focar na rotina "
          "`functionLogonSAP` para verificar a lógica de integração com o SAP. Isso pode ser um bom ponto de partida para otimizar o fluxo geral.")
ACTION = 'Substitua "Rascunho" por "Aprovado"'
REQUEST = NS(app=NS(state=NS(config=NS(TASK_MODEL=None))))


def scope(record, complete):
    # Do not import the live model manager, which owns llama-server process cleanup.
    utils = Path(__file__).parents[1] / "neveai/utils"
    path = utils / "middleware.py"
    tree = ast.parse(path.read_text(encoding="utf8"))
    names = {"_accepts_document_offer", "_confirmed_document_offer", "_authorized_read_files",
             "_plan_attachment_file_generation", "_get_file_generation_source_payloads", "_get_accessible_file_content",
             "_read_native_file_generation_content", "_requests_document_style", "_build_file_generation_fallback_plan",
             "_single_workbook_attachment", "_confirmed_analysis_messages", "_workbook_review", "_workbook_review_reply",
             "_publish_workbook_review", "_route_document_turn", "_open_workbook_improvement",
             "_faithful_review_reply", "_review_reply_hash", "_review_changes"}
    module = ast.parse("from __future__ import annotations")
    module.body.extend(n for n in tree.body if getattr(n, "name", None) in names)
    module.body.extend(n for n in ast.parse((utils / "misc.py").read_text(encoding="utf-8-sig")).body
                       if getattr(n, "name", None) == "set_last_user_message_content")
    process = next(n for n in tree.body if getattr(n, "name", None) == "process_chat_payload")
    decision = next(n for n in ast.walk(process) if isinstance(n, ast.If) and "_accepts_document_offer(prompt)" in ast.unparse(n.test))
    wrapper = ast.parse("async def decide(prompt, form_data, user, confirmation_exchange, previous_turn_files, current_turn_files):\n"
                        " confirmed_file = None\n pass\n return document_turn, prompt, confirmed_file").body[0]
    resolution = next(n for n in ast.walk(process) if isinstance(n, ast.If) and ast.unparse(n.test) == "document_turn == 'confirm_offer'")
    wrapper.body[1:2] = [ast.parse("file_generation_files = previous_turn_files").body[0], decision, resolution]
    module.body.append(wrapper)
    db = NS(get_file_by_id=lambda fid: record if fid == record.id else None,
            get_file_by_id_and_user_id=lambda fid, uid: record if (fid, uid) == (record.id, record.user_id) else None)
    env = dict(Files=db, FILE_GENERATION_OUTPUT_FORMATS={"txt", "docx", "xlsb", "xlsm"}, asyncio=asyncio, re=re,
               unicodedata=unicodedata, json=json, Path=Path, copy=copy, log=logging.getLogger(__name__),
               request=REQUEST, models={}, metadata={"files": None}, sap=sap, macro_action=macro_action,
               open_improvement=False, clarified_workbook=None,
               TASKS=NS(FUNCTION_CALLING="function_calling"), get_task_model_id=lambda model, *_: model,
               _get_json_response_content=lambda r:r, _load_model_json=json.loads, get_content_from_message=lambda m:m["content"],
               generate_chat_completion=complete, strip_reasoning_text_artifacts=lambda s:re.sub(r"<think>.*?</think>", "", s, flags=re.S))
    exec(compile(module, str(path), "exec"), env)
    return env


def record_for(path):
    return NS(id="bound", filename=path.name, path=str(path), user_id="owner", data={}, meta={})


def exchange(offer):
    return [{"role":"user","content":FIRST}, {"role":"assistant","content":offer}, {"role":"user","content":CONFIRM}]


def dispatch(env, chain, *, owner=True, cards=None, current=None):
    # The on-wire form and the persisted branch are not the same object.
    body = {"model":"local-test", "messages":copy.deepcopy(chain)}
    result = asyncio.run(env["decide"](chain[-1]["content"], body, NS(id="owner" if owner else "other", role="user"), chain,
                         [{"id":"bound","type":"file","name":"spoof.txt"}] if cards is None else cards, current or []))
    assert env["metadata"]["files"] is None
    return result, body


@pytest.mark.parametrize("text", [CONFIRM, "Sim, pode fazer.", "Fa\u00e7a isso", "go ahead"])
def test_assent(text):
    assert scope(record_for(Path("a.txt")), None)["_accepts_document_offer"](text)


@pytest.mark.parametrize("text", ["pode fazer isso?", "nao faca", "sim, mas nao altere o original", "talvez", "outro assunto"])
def test_not_blanket_permission(text):
    assert not scope(record_for(Path("a.txt")), None)["_accepts_document_offer"](text)


@pytest.mark.parametrize("kwargs", [{"owner":False}, {"cards":[{"type":"file","id":"other"}]},
                                    {"current":[{"type":"file","id":"new"}]}, {"cards":[{},{}]}])
def test_no_write_for_unbound_confirmation(tmp_path, kwargs):
    model = AsyncMock(side_effect=AssertionError("no authorized source"))
    result, _ = dispatch(scope(record_for(tmp_path / "a.txt"), model), exchange(ACTION), **kwargs)
    assert result == ("chat", CONFIRM, None)
    model.assert_not_called()


def test_unambiguous_recommended_inspection_does_not_depend_on_model_choice(tmp_path):
    model = AsyncMock(side_effect=AssertionError("No inferred write or second classifier needed"))
    result, _ = dispatch(scope(record_for(tmp_path / "workbook.xlsb"), model), exchange(LEGACY))
    assert result[0] == "read" and "functionLogonSAP" in result[1] and "changeStockUSE" not in result[1]
    model.assert_not_called()


def test_live_txt_infinitive_uses_literal_executor_not_superseded_history(tmp_path):
    path = tmp_path / "controle.txt"
    original = b"Estado: Rascunho\nNao alterar o lote\n"
    path.write_bytes(original)
    action = 'substituir "Rascunho" por "Aprovado" no arquivo TXT anexo'
    model = AsyncMock(return_value=json.dumps({"mode":"use_file","action":action}))
    env = scope(record_for(path), model)
    (mode, prompt, _), _ = dispatch(env, exchange(f"Posso {action}; gostaria que eu enviasse a versao editada?"))
    assert mode == "use_file" and prompt == ACTION
    snap = inspect_document_path(str(path), "txt")
    changes = asyncio.run(propose_document_edits(snap, prompt, AsyncMock(side_effect=AssertionError("unneeded inference"))))
    assert apply_document_edits(snap, changes)[0] == original.replace(b"Rascunho",b"Aprovado")


def test_old_recommendation_is_read_then_one_concrete_patch_offer(tmp_path):
    from pyopenvba import ExcelFile
    from neveai.utils.macro_workbooks import authorize_write, propose_vba_edits
    from zipfile import ZipFile

    path = tmp_path / "teste.xlsb"
    target = "ValidarPedido"
    with ExcelFile.create_new(path) as wb:
        wb.vba_project().add_module("Pedidos", "Sub Outro()\r\nEnd Sub\r\nSub ValidarPedido()\r\n"
                                    "    Dim sobra As Long\r\n    MsgBox \"Concluido\"\r\nEnd Sub\r\n")
        wb.save()
    raw = path.read_bytes()
    card, user = {"id":"bound","type":"file","name":path.name}, NS(id="owner",role="user")
    action = "focar na rotina ValidarPedido para verificar a integridade"
    old = exchange("Existem as rotinas Outro e ValidarPedido. Uma sugestão é " + action + ".")
    old[-1]["content"] = SEMANTIC
    natural = "Em ValidarPedido, encontrei uma declaração local sem uso. Posso remover essa declaração numa cópia do XLSB?"
    model = AsyncMock(side_effect=[json.dumps({"mode":"read","action":action}),natural])
    env = scope(record_for(path), model)
    (mode, objective, _), _ = dispatch(env, old)
    assert mode == "read" and objective == action
    preview = env["_workbook_review"](card, user, objective)
    assert preview and preview["can_edit"] and preview["target"] == target
    assert env["_workbook_review"](card, user, discover=True) == preview
    emitter, meta = AsyncMock(), {}
    asyncio.run(env["_publish_workbook_review"](preview, meta, emitter, REQUEST, {"model":"q"}, user, {}))
    status, replace, _ = [c.args[0] for c in emitter.await_args_list]
    assert replace["data"]["content"] == natural and meta["skip_llm"]
    assert path.read_bytes() == raw and list(tmp_path.iterdir()) == [path]
    accepted = exchange(natural)
    accepted[1]["_review_offer"] = status["data"]["review_offer"]
    for field in ("sha256","source_id","target","reply_sha256","operation_sha256"):
        stale = copy.deepcopy(accepted)
        stale[1]["_review_offer"][field] = "incorrect"
        assert dispatch(env, stale)[0][0] == "chat"
    (mode, objective, _), _ = dispatch(env, accepted)
    assert mode == "use_file" and target in objective
    snap = inspect_document_path(str(path), "xlsb")
    ops = asyncio.run(propose_vba_edits(snap, objective, AsyncMock(side_effect=AssertionError("no VBA to the model"))))
    authorize_write({"user_prompt":objective,"vba_request":{"action":"edit","format":"xlsb","source":"bound"}},
                    "xlsb","bound",snap.digest,ops)
    after, receipt = apply_document_edits(snap, ops)
    result = tmp_path / "copia.xlsb"
    result.write_bytes(after)
    with ZipFile(path) as a, ZipFile(result) as b:
        assert {n for n in a.namelist() if a.read(n) != b.read(n)} == {"xl/vbaProject.bin"}
    assert receipt["validation"] == "vba_roundtrip" and path.read_bytes() == raw


def test_fresh_workbook_without_safe_change_returns_measured_finding(tmp_path):
    from pyopenvba import ExcelFile

    path = tmp_path / "limpo.xlsb"
    with ExcelFile.create_new(path) as wb:
        wb.vba_project().add_module("Pedidos", 'Sub ValidarPedido()\r\n    MsgBox "Concluido"\r\nEnd Sub\r\n')
        wb.save()
    original = path.read_bytes()
    env = scope(record_for(path), AsyncMock(return_value=""))
    card = {"id":"bound","name":path.name,"type":"file"}
    preview = env["_workbook_review"](card, NS(id="owner",role="user"), discover=True)
    assert preview["target"] == "ValidarPedido" and not preview["can_edit"]
    emitter = AsyncMock()
    asyncio.run(env["_publish_workbook_review"](preview, {}, emitter, REQUEST, {"model":"q"}, None, {}))
    events = [c.args[0] for c in emitter.await_args_list]
    assert [e["type"] for e in events] == ["replace","chat:completion"]
    assert preview["summary"] in events[0]["data"]["content"] and "?" not in events[0]["data"]["content"]
    assert path.read_bytes() == original


def test_invalid_verbalization_falls_back_without_renewing_accepted_offer(tmp_path):
    env = scope(record_for(tmp_path/"a.xlsb"), AsyncMock(return_value="Vou executar a macro. Pode confirmar?"))
    review = dict(target="Auditar", summary="Há declaração local escalar sem uso.", format="xlsb",
                  source_id="bound",sha256="x",can_edit=True)
    emitter = AsyncMock()
    asyncio.run(env["_publish_workbook_review"](review, {}, emitter, REQUEST, {"model":"q"}, None, {}, allow_offer=False))
    assert [c.args[0]["type"] for c in emitter.await_args_list] == ["replace", "chat:completion"]
    assert "?" not in emitter.await_args_list[0].args[0]["data"]["content"]


def test_type_annotation_offer_never_promises_removal(tmp_path):
    correct = "Na rotina Somar, o tipo da declaração local está implícito. Posso explicitar As Variant numa cópia?"
    wrong = "Na rotina Somar, o tipo é Variant. Posso remover a declaração sem uso numa cópia?"
    review = dict(target="Somar", summary="Há declaração local com tipo Variant implícito.", format="xlsb",
                  source_id="bound", sha256="x", can_edit=True)
    for response in (correct, wrong):
        model = AsyncMock(return_value=response)
        env = scope(record_for(tmp_path/"a.xlsb"), model)
        emitter = AsyncMock()
        asyncio.run(env["_publish_workbook_review"](review, {}, emitter, REQUEST, {"model":"q"}, None, {}))
        status, replace, _ = [c.args[0] for c in emitter.await_args_list]
        assert status["data"]["review_offer"]["operation_sha256"]
        reply = replace["data"]["content"]
        assert "As Variant" in reply and "remov" not in reply
        assert (reply == response) == (response == correct)


@pytest.mark.parametrize("offer,mode,action,expected", [
    (ACTION, "use_file", ACTION, "use_file"),
    ("Posso analisar a rotina de estoque.", "read", "analisar a rotina de estoque", "read"),
    ("Posso analisar a rotina de estoque.", "use_file", "analisar a rotina de estoque", "read"),
    (ACTION, "use_file", 'Delete all lines', "chat"),
    (ACTION + " ou remova todas as linhas.", "use_file", ACTION, "chat"),
    ("<details>" + ACTION + "</details> Como posso ajudar?", "use_file", ACTION, "chat"),
    ("Qual seria a mudanca?", "unclear", "", "chat"),
])
def test_resolves_only_the_visible_offer(tmp_path, offer, mode, action, expected):
    complete = AsyncMock(return_value=json.dumps({"mode":mode, "action":action}))
    result, body = dispatch(scope(record_for(tmp_path / "real.txt"), complete), exchange(offer))
    assert result[0] == expected
    if expected != "chat":
        assert body["messages"][-1]["content"] == action
        assert result[2] == {"type":"file", "id":"bound", "name":"real.txt"}


@pytest.mark.skipif(not os.getenv("NEVEAI_TEST_STOCK_ORIGINAL"), reason="opt-in original QA workbook, no model or server")
def test_original_stock_generic_offer_then_one_copy(tmp_path):
    import hashlib
    from zipfile import ZipFile
    from io import BytesIO
    from neveai.utils.macro_workbooks import authorize_write, propose_vba_edits
    from scripts.test_document_confirmation_live import verify_variant_delta

    data = Path(os.environ["NEVEAI_TEST_STOCK_ORIGINAL"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == "ab4f538ad42acc663de3c051ff4029c53efcd5a9d691a9b7efdebfddd108d933"
    src = tmp_path/"estoque.xlsb"
    src.write_bytes(data)
    card, user = {"id":"bound","name":src.name,"type":"file"}, NS(id="owner",role="user")
    env = scope(record_for(src), AsyncMock(return_value=""))
    facts = env["_workbook_review"](card, user, discover=True)
    assert facts and facts["can_edit"] and "As Variant" in env["_review_changes"](facts)
    emitter = AsyncMock()
    asyncio.run(env["_publish_workbook_review"](facts, {}, emitter, REQUEST, {"model":"q"}, user, {}))
    status, replace, _ = [c.args[0] for c in emitter.await_args_list]
    chain = exchange(replace["data"]["content"])
    chain[0]["content"] = "Melhore a macro por completo"
    chain[1]["_review_offer"] = status["data"]["review_offer"]
    assert list(tmp_path.iterdir()) == [src] and src.read_bytes() == data
    (mode, objective, _), _ = dispatch(env, chain)
    assert mode == "use_file" and facts["target"] in objective
    snap = inspect_document_path(str(src), "xlsb")
    proposal = asyncio.run(propose_vba_edits(snap, objective, AsyncMock(side_effect=AssertionError("no model"))))
    assert proposal == facts["proposal"]
    authorize_write({"user_prompt":objective,"vba_request":{"action":"edit","format":"xlsb","source":"bound"}},
                    "xlsb","bound",snap.digest,proposal)
    content, receipt = apply_document_edits(snap, proposal)
    assert receipt["validation"] == "vba_roundtrip" and src.read_bytes() == data
    with ZipFile(src) as a, ZipFile(BytesIO(content)) as b:
        assert set(a.namelist()) == set(b.namelist())
        assert [n for n in a.namelist() if a.read(n) != b.read(n)] == ["xl/vbaProject.bin"]
    verify_variant_delta(src, content, chain[1]["content"].lower())


def live_inference():
    import requests

    model = os.environ["NEVEAI_TEST_CONFIRM_MODEL"]
    h = requests.Session()
    root = "http://127.0.0.1:8080"
    h.headers["Authorization"] = "Bearer " + h.get(root+"/api/v1/auths/", timeout=5).json()["token"]
    async def infer(request, form_data, user):
        assert not h.get(root+"/api/tasks", timeout=5).json()["tasks"]
        state = h.get(root+"/llamacpp/media-state", timeout=5).json()
        assert not state["busy"] and model in [x["id"] for x in state["loaded_models"]]
        resp = h.post(root+"/api/chat/completions", json={**form_data,"model":model,"stream":False},timeout=120)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]
    return infer


@pytest.mark.skipif(not os.getenv("NEVEAI_TEST_CONFIRM_MODEL"), reason="opt-in real Qwen transport")
def test_real_model_two_turns_and_native_executor(tmp_path):
    infer = live_inference()
    async def edit_complete(messages, schema):
        return json.loads(await infer(None, {"messages":messages,"temperature":0,"no_think":True,
            "response_format":{"type":"json_schema","json_schema":{"name":"edits","schema":schema}}},None))

    path = tmp_path / "controle.txt"
    original = b"Estado: Rascunho\nPreserve: PONTE-823\n"
    path.write_bytes(original)
    env = scope(record_for(path), infer)
    first = asyncio.run(infer(None, {"messages":[{"role":"user","content":FIRST}],"temperature":0,"max_tokens":350,
                            "no_think":True,"reasoning_mode":"quick"}, None))
    (mode, action, card), body = dispatch(env, exchange(first))
    assert mode == "use_file", first
    plan = asyncio.run(env["_plan_attachment_file_generation"](REQUEST, body, NS(id="owner",role="user"), {}, action, [card], True))
    assert plan["edit_mode"] == "patch" and plan["output_format"] == "txt"
    snapshot = inspect_document_path(str(path), "txt")
    changes = asyncio.run(propose_document_edits(snapshot, action, edit_complete))
    output, report = apply_document_edits(snapshot, changes)
    assert output == original.replace(b"Rascunho", b"Aprovado") and path.read_bytes() == original
    assert report["validation"] == "passed"


@pytest.mark.skipif(not os.getenv("NEVEAI_TEST_CONFIRM_XLSB"), reason="opt-in real disposable XLSB")
def test_real_workbook_review_then_confirmed_copy(tmp_path):
    from zipfile import ZipFile
    from neveai.utils.macro_workbooks import authorize_write, propose_vba_edits
    from neveai.utils.document_edit_intent import enforce_attachment_plan
    original = Path(os.environ["NEVEAI_TEST_CONFIRM_XLSB"]).read_bytes()
    path = tmp_path / "estoque.xlsb"
    path.write_bytes(original)
    env = scope(record_for(path), live_inference())
    user = NS(id="owner", role="user")
    card = {"id":"bound","name":path.name,"type":"file"}

    legacy = exchange(LEGACY)
    legacy[0]["content"] = "Melhore a macro por completo"
    legacy[-1]["content"] = SEMANTIC
    (mode, action, _), _ = dispatch(env, legacy)
    assert mode == "read" and "functionLogonSAP" in action and "changeStockUSE" not in action, (mode, action)
    review = env["_workbook_review"](card, user, action)
    assert review["target"] == "functionLogonSAP" and review["summary"]
    if not review["can_edit"]:
        emitter, metadata = AsyncMock(), {}
        asyncio.run(env["_publish_workbook_review"](review, metadata, emitter, REQUEST, {"model":"local-test"}, user, {}))
        assert [c.args[0]["type"] for c in emitter.await_args_list] == ["replace", "chat:completion"]
        assert metadata["skip_llm"]
    assert path.read_bytes() == original and list(tmp_path.iterdir()) == [path]

    # Fresh generic request should find a verified correction without any supplied routine name.
    proposed = env["_workbook_review"](card, user, discover=True)
    assert proposed and proposed["can_edit"]
    for offer in ([review, proposed] if review["can_edit"] else [proposed]):
        emitter, metadata = AsyncMock(), {}
        asyncio.run(env["_publish_workbook_review"](offer, metadata, emitter, REQUEST, {"model":"local-test"}, user, {}))
        status, replace, done = [c.args[0] for c in emitter.await_args_list]
        assert metadata["skip_llm"] and done["data"]["done"]
        follow = exchange(replace["data"]["content"])
        follow[0]["content"] = "Melhore a macro por completo"
        follow[1]["_review_offer"] = status["data"]["review_offer"]
        follow[-1]["content"] = CONFIRM if offer is proposed else SEMANTIC
        (mode, objective, _), body = dispatch(env, follow)
        assert mode == "use_file" and offer["target"] in objective
        plan = asyncio.run(env["_plan_attachment_file_generation"](REQUEST, body, user, {}, objective, [card], True))
        enforce_attachment_plan(objective, [card], plan)
        assert plan["review_target"] == offer["target"].lower() and not plan["review_only"]
        snap = inspect_document_path(str(path), "xlsb")
        changes = asyncio.run(propose_vba_edits(snap, objective, AsyncMock(side_effect=AssertionError("model saw VBA"))))
        authorize_write({"user_prompt": objective, "vba_request":{"source":"bound","format":"xlsb","action":"edit"}},
                        "xlsb", "bound", snap.digest, changes)
        content, receipt = apply_document_edits(snap, changes)
        result = tmp_path / "copia.xlsb"
        result.write_bytes(content)
        assert receipt["validation"] == "vba_roundtrip" and path.read_bytes() == original
        with ZipFile(path) as a, ZipFile(result) as b:
            assert set(a.namelist()) == set(b.namelist())
            assert [n for n in a.namelist() if a.read(n) != b.read(n)] == ["xl/vbaProject.bin"]
