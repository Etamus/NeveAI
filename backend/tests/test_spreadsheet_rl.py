"""Use NEVEAI_TEST_SPREADSHEET_RL_REAL=1 to exercise both middleware branches with pinned weights."""

import ast
import asyncio
import hashlib
import io
import json
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from neveai.utils import spreadsheet_rl as rl, spreadsheet_rl_weights as weights


REQUEST = "Crie uma planilha com a aba Estoque, os cabe\u00e7alhos Produto e Quantidade e uma linha com Caf\u00e9 e 12."
EDIT = "Altere a quantidade na c\u00e9lula B2 para 37."
BOOK = {"sheets": [{"name": "Estoque", "rows": [["Produto", "Quantidade"], ["Caf\u00e9", 12]]}]}


def test_literal_addresses_work_without_pilot(monkeypatch):
    monkeypatch.delenv("NEVEAI_SPREADSHEET_RL", raising=False)
    request = 'Crie uma planilha XLSX com uma única aba "Teste A": B2=23.5; A1: "001"; B1: Peso'
    out = asyncio.run(rl.try_create(request, {"operation":"create"}))
    assert json.loads(out) == {"sheets":[{"name":"Teste A", "rows":[["001","Peso"],[None,23.5]]}]}
    for text in (
        'Create a workbook with a single sheet Data: A1 1; A1 2',
        'Crie uma planilha com a aba Dados: A1 10; B2 20. Inclua um gráfico',
        'Crie uma planilha com a aba Dados: A1 100; B2 =X()',
    ):
        assert rl._literal_grid(text) is None
    assert asyncio.run(rl.try_create(request, {"operation":"create","source_payloads":[{"id":"1"}]})) is None


def middleware(name, complete, **kwargs):
    # Execute the actual completion branch without importing the live model manager or database.
    path = weights.ROOT / "backend/neveai/utils/middleware.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == name)
    module = ast.parse("from __future__ import annotations")
    module.body.append(node)
    scope = dict(
        time=time, json=json, TASKS=NS(FUNCTION_CALLING="function_calling"),
        generate_chat_completion=complete, get_task_model_id=lambda model, *_: model,
        get_last_user_message=lambda messages: messages[-1]["content"],
        _get_file_generation_format_guidance=lambda _: "", _get_file_generation_response_format=lambda _: None,
        **kwargs,
    )
    exec(compile(module, str(path), "exec"), scope)
    return scope[name]


def create(complete, fmt="xlsx", repairs=None):
    request = NS(app=NS(state=NS(config=NS(TASK_MODEL=None))))
    body = {"model": "chat-selected", "messages": [{"role": "user", "content": REQUEST}]}
    return asyncio.run(middleware("_generate_attachment_deliverable", complete)(
        request, body, None, {}, fmt, None, {"operation": "create"}, repair_issues=repairs
    ))


@pytest.mark.parametrize("bad", [
    {"code": "noop"}, {"sheets": []}, {"sheets": [{"name": "A/B", "rows": [[1]]}]},
    {"sheets": [{"name": "A", "rows": [["=WEBSERVICE(\"https://example.invalid\")"]]}]},
    {"sheets": [{"name": "A", "rows": [[{"exec": "x"}]]}]},
    {"sheets": [{"name": "A", "rows": [[float("nan")]]}]},
    {"sheets": [{"name": "A", "rows": [["\x01"]]}]},
    {"sheets": [{"name": "A", "rows": [[1]]}, {"name": "a", "rows": [[2]]}]},
])
def test_book_is_data_only(bad):
    assert not rl._validate_book(bad)
    assert rl._validate_book(BOOK)
    assert rl._value("=SUM(B2:B3)")


@pytest.mark.parametrize("mode,fmt,repairs", [
    ("", "xlsx", None), ("pilot", "docx", None), ("pilot", "xlsx", ["repair"]),
    ("pilot", "xlsx", None),
])
def test_creation_fallback_preserves_selected_model(monkeypatch, mode, fmt, repairs):
    monkeypatch.setenv("NEVEAI_SPREADSHEET_RL", mode)
    infer = AsyncMock(return_value={"code": "not a workbook"})
    monkeypatch.setattr(rl, "_attempt", infer)
    complete = AsyncMock(side_effect=LookupError("usual completion"))
    with pytest.raises(LookupError, match="usual completion"):
        create(complete, fmt, repairs)
    assert complete.await_args.kwargs["form_data"]["model"] == "chat-selected"
    assert infer.await_count == int(mode == "pilot" and fmt == "xlsx" and not repairs)


def test_pilot_does_not_route_attachment_research_or_chunks(monkeypatch):
    monkeypatch.setenv("NEVEAI_SPREADSHEET_RL", "pilot")
    infer = AsyncMock()
    monkeypatch.setattr(rl, "_attempt", infer)
    for update in [{"source_payloads": [{}]}, {"research_sources": [{}]}, {"_chunk_count": 2}, {"operation": "convert"}]:
        assert asyncio.run(rl.try_create(REQUEST, {"operation": "create", **update})) is None
    infer.assert_not_awaited()


def test_schema_valid_but_invented_values_fall_back(monkeypatch):
    monkeypatch.setenv("NEVEAI_SPREADSHEET_RL", "pilot")
    for value in ("Valor", 1, 120, "novo"):
        bad = {"sheets": [{"name": "Estoque", "rows": [["Produto"], ["Caf\u00e9"], [value]]}]}
        monkeypatch.setattr(rl, "_attempt", AsyncMock(return_value=bad))
        assert asyncio.run(rl.try_create(REQUEST, {"operation": "create"})) is None


@pytest.mark.parametrize("error", [FileNotFoundError(), ValueError(), subprocess.TimeoutExpired("worker", 90)])
def test_missing_corrupt_or_timed_out_worker_falls_back(monkeypatch, error):
    monkeypatch.setenv("NEVEAI_SPREADSHEET_RL", "pilot")
    def fail(*args):
        raise error
    monkeypatch.setattr(rl, "_infer", fail)
    assert asyncio.run(rl.try_create(REQUEST, {"operation": "create"})) is None


@pytest.mark.parametrize("answer", [
    {"cell": "B2", "value": 39}, {"cell": "B3", "value": 37}, {"cell": "B2", "value": "37"},
    {"cell": "B2", "value": "=HYPERLINK(A1)"}, {"cell": "B2", "value": 37, "code": "x"},
])
def test_invalid_edit_never_enters_native_planner(monkeypatch, answer):
    monkeypatch.setenv("NEVEAI_SPREADSHEET_RL", "pilot")
    monkeypatch.setattr(rl, "_attempt", AsyncMock(return_value=answer))
    messages = [{"content": json.dumps({"objective": EDIT, "format": "xlsx", "batches": 1,
        "elements": [{"id": "id", "cell": "B2", "text": "12"}]})}]
    complete = AsyncMock(return_value='{"edits":[]}')
    edit = middleware("complete_edit", complete, output_format="xlsx", snapshot=NS(inventory={"sheets":1}),
        task_model_id="chat-selected", user=None, request=None, _get_json_response_content=lambda x:x,
        _load_model_json=json.loads)
    assert asyncio.run(edit(messages, {})) == {"edits":[]}
    assert complete.await_args.kwargs["form_data"]["model"] == "chat-selected"


def test_prep_repairs_only_with_verified_pinned_bytes(tmp_path, monkeypatch):
    target = tmp_path / weights.FILENAME
    good = b"valid-test-weight"
    monkeypatch.setattr(weights, "weights_path", lambda: target)
    monkeypatch.setattr(weights, "SIZE", len(good))
    monkeypatch.setattr(weights, "SHA256", hashlib.sha256(good).hexdigest())
    target.write_bytes(b"x" * len(good))
    fetched = []
    def download(**args):
        assert args["repo_id"] == weights.REPO and args["revision"] == weights.REVISION
        dest = Path(args["local_dir"]) / args["filename"]
        dest.write_bytes(good if fetched else b"corrupt")
        fetched.append(dest)
        return str(dest)
    monkeypatch.setattr("huggingface_hub.hf_hub_download", download)
    with pytest.raises(ValueError):
        weights.prepare()
    assert target.read_bytes() == b"x" * len(good)
    assert weights.prepare() == target
    assert weights.prepare() == target and target.read_bytes() == good and len(fetched) == 2


@pytest.mark.skipif(os.getenv("NEVEAI_TEST_SPREADSHEET_RL_REAL") != "1", reason="requires pinned 4B weights")
def test_real_portuguese_create_and_edit_roundtrip(monkeypatch):
    from openpyxl import load_workbook
    from neveai.utils.document_edit_planner import propose_document_edits
    from neveai.utils.document_edits import apply_document_edits, inspect_document
    from neveai.utils.generated_files import _build_xlsx

    monkeypatch.setenv("NEVEAI_SPREADSHEET_RL", "pilot")
    no_chat = AsyncMock(side_effect=AssertionError("unexpected fallback"))
    body, reasoning, _, sources = create(no_chat)
    assert not sources and not reasoning
    assert json.loads(body) == BOOK
    original = _build_xlsx(body)
    snapshot = inspect_document(original, "xlsx")
    complete = middleware("complete_edit", no_chat, output_format="xlsx", snapshot=snapshot)
    edits = asyncio.run(propose_document_edits(snapshot, EDIT, complete))
    modified, report = apply_document_edits(snapshot, edits)
    assert report["validation"] == "passed"
    for content, number in ((original, 12), (modified, 37)):
        book = load_workbook(io.BytesIO(content))
        assert book.sheetnames == ["Estoque"]
        assert list(book.active.values) == [("Produto", "Quantidade"), ("Caf\u00e9", number)]
        assert book.active["B2"].data_type == "n" and book.active.freeze_panes == "A2"
        book.close()
    no_chat.assert_not_awaited()


@pytest.mark.skipif(os.getenv("NEVEAI_TEST_SPREADSHEET_RL_REAL") != "1", reason="requires pinned 4B weights")
def test_real_portuguese_formula(monkeypatch):
    monkeypatch.setenv("NEVEAI_SPREADSHEET_RL", "pilot")
    request = "Crie uma aba Vendas. A1 deve conter Valor, A2 o n\u00famero 10, A3 o n\u00famero 25 e A4 a f\u00f3rmula =SUM(A2:A3)."
    body = asyncio.run(rl.try_create(request, {"operation": "create"}))
    assert json.loads(body) == {"sheets": [{"name": "Vendas", "rows": [["Valor"], [10], [25], ["=SUM(A2:A3)"]]}]}
