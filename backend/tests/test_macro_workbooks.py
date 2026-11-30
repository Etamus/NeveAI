import ast
import asyncio
import hashlib
import io
import json
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Optional
from unittest.mock import AsyncMock, Mock

import pytest
from pyopenvba import ExcelFile

from neveai.utils.document_edits import (
    apply_document_edits,
    inspect_document,
    inspect_document_path,
)
from neveai.utils.document_validation import validate_document_output
from neveai.utils.generated_files import (
    FORMAT_ALIASES,
    GeneratedFileError,
    MIME_TYPES,
    build_generated_file,
)
from neveai.utils.macro_workbooks import (
    authorize_write,
    macro_action,
    macro_plan,
    propose_vba_edits,
    table_question,
)

MODULE = {
    "name": "Mensagens",
    "source": 'Option Explicit\nSub Saudacao()\n    MsgBox "Ola"\nEnd Sub',
}


def book(fmt):
    name, data, mime = build_generated_file(
        "Exemplo." + fmt, json.dumps(MODULE), fmt, prefer_officecli=True
    )
    assert name == "Exemplo." + fmt and mime == MIME_TYPES[fmt]
    return data


def entries(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {n: archive.read(n) for n in archive.namelist()}


@pytest.mark.parametrize("fmt", ["xlsm", "xlsb"])
def test_macro_only_read_exposes_dialogue_not_code(tmp_path, fmt):
    from neveai.utils.macro_workbooks import workbook_display_messages

    original = tmp_path / ("messages." + fmt)
    original.write_bytes(book(fmt))
    assert workbook_display_messages(original) == ["Ola"]
    snap = inspect_document_path(original, fmt)
    complete = AsyncMock(side_effect=AssertionError("Unexpected model rewrite"))
    edits = asyncio.run(propose_vba_edits(snap, 'Na macro, replace "Ola" with "Nova".', complete))
    assert len(edits) == 1 and edits[0]["new_text"].strip() == 'MsgBox "Nova"'


def package(parts):
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as archive:
        for key, value in parts.items():
            archive.writestr(key, value)
    return result.getvalue()


@pytest.mark.parametrize("fmt", ["xlsm", "xlsb"])
def test_create_patch_add_reopen_and_preserve_opaque_parts(tmp_path, fmt):
    data = package(
        {**entries(book(fmt)), "customXml/opaque.bin": b"\x00do not serialize me"}
    )
    original = tmp_path / ("original." + fmt)
    original.write_bytes(data)
    snapshot = inspect_document_path(original, fmt, None)
    line = next(e for e in snapshot.elements if "MsgBox" in e["text"])
    edit = {
        "id": line["id"],
        "old_text": line["text"],
        "new_text": '    MsgBox "Revisado"',
    }
    output, report = apply_document_edits(snapshot, [edit])
    assert (
        report["changed_elements"] == 1 and report["output_sha256"] != snapshot.digest
    )
    add = {
        "name": "Formato",
        "source": 'Sub Formatar()\nThisWorkbook.Worksheets(1).Range("A1:C2").Font.Bold = True\nEnd Sub',
    }
    combined, _ = apply_document_edits(
        inspect_document(output, fmt), [{"add_module": add}]
    )
    with ExcelFile(original) as before:
        modules = before.vba_modules()
    final = tmp_path / ("result." + fmt)
    final.write_bytes(combined)
    with ExcelFile(final) as after:
        for name, source in modules.items():
            assert after.get_module(name) == (
                source.replace('"Ola"', '"Revisado"') if name == "Mensagens" else source
            )
        assert add["source"].replace("\n", "\r\n") in after.get_module("Formato")
    a, b = entries(data), entries(combined)
    assert a.keys() == b.keys()
    assert [n for n in a if a[n] != b[n]] == ["xl/vbaProject.bin"]
    assert original.read_bytes() == snapshot.data == data
    assert "vba_project_structure" in validate_document_output(combined, fmt)["checks"]
    with pytest.raises(GeneratedFileError):
        validate_document_output(combined, "xlsm" if fmt == "xlsb" else "xlsb")
    with pytest.raises(GeneratedFileError):
        apply_document_edits(inspect_document(combined, fmt), [{"add_module": add}])


@pytest.mark.parametrize(
    "source",
    [
        'Sub Auto_Open()\nMsgBox "ola"\nEnd Sub',
        'Sub Teste()\nShell "hello"\nEnd Sub',
        'Sub Teste()\nMsgBox "ok": OtherProc\nEnd Sub',
        'Sub Teste()\nRange("A1").Value = "=1+1"\nEnd Sub',
        'Sub Teste()\nMsgBox "ok" _\n & OtherProc()\nEnd Sub',
        'Sub Teste()\nMsgBox "ok"\nEnd Sub\nSub Outro()\nEnd Sub',
        'Sub Teste()\nMsgBox "ok"\n\x27 comment\rBad\nEnd Sub',
    ],
)
def test_fail_closed_on_nonmanual_or_unknown_source(source):
    with pytest.raises(GeneratedFileError):
        build_generated_file(
            "test.xlsm", json.dumps({"name": "Modulo", "source": source})
        )


def test_no_coercion_or_codepage_loss():
    with pytest.raises(GeneratedFileError):
        build_generated_file(
            "test.xlsb", json.dumps(dict(MODULE, sheets=[{"name": "lost"}]))
        )
    with pytest.raises(GeneratedFileError):
        build_generated_file(
            "test.xlsb",
            json.dumps({**MODULE, "source": MODULE["source"].replace("Ola", "\u4f60")}),
        )
    with pytest.raises(GeneratedFileError):
        build_generated_file("test.xlsb", json.dumps(dict(MODULE, name="../bad")))


def test_reject_signed_protected_missing_project_and_stale_lines(monkeypatch):
    data = book("xlsm")
    parts = entries(data)
    with pytest.raises(GeneratedFileError, match="assina"):
        inspect_document(
            package({**parts, "_xmlsignatures/sig1.xml": b"<sig/>"}), "xlsm"
        )
    with pytest.raises(GeneratedFileError):
        inspect_document(
            package({n: v for n, v in parts.items() if n != "xl/vbaProject.bin"}),
            "xlsm",
        )
    snapshot = inspect_document(data, "xlsm")
    line = next(e for e in snapshot.elements if "MsgBox" in e["text"])
    edit = dict(id=line["id"], old_text=line["text"], new_text='MsgBox "Nova"')
    for changes in (
        [dict(edit, id="sheet1:A1")],
        [dict(edit, old_text="stale")],
        [edit, edit],
        [dict(edit, value_type="formula")],
        [dict(edit, new_text="End Sub\nSub Auto_Open()")],
        [dict(edit, style={"bold": True})],
    ):
        with pytest.raises(GeneratedFileError):
            apply_document_edits(snapshot, changes)
    original_project = ExcelFile.vba_project

    def protected(wb):
        project = original_project(wb)
        project.protection.cmg = "00" * 12
        return project

    monkeypatch.setattr(ExcelFile, "vba_project", protected)
    with pytest.raises(GeneratedFileError, match="protegido"):
        apply_document_edits(snapshot, [edit])


def test_vba_signature_rejected_before_save(monkeypatch):
    data = book("xlsb")
    monkeypatch.setattr(
        ExcelFile, "vba_signature", lambda self: SimpleNamespace(present=True)
    )
    monkeypatch.setattr(
        ExcelFile, "save", lambda *args: pytest.fail("signed file reached save")
    )
    with pytest.raises(GeneratedFileError, match="assinado"):
        inspect_document(data, "xlsb")


@pytest.mark.parametrize(
    "prompt,action",
    [
        ("Crie uma planilha do Excel com uma macro que mostre uma mensagem", "add"),
        ("Adicione uma macro VBA ao arquivo anexado", "add"),
        ("Crie um arquivo .xlsb com uma macro, sem executar", "add"),
        ('Na macro, troque "Ola" por "Oi"', "edit"),
        ("Ajuste o codigo VBA da planilha", "edit"),
        ("Fa\u00e7a uma c\u00f3pia exata da planilha anexada", "copy"),
        ('Crie um texto com a frase "crie uma macro"', ""),
        ("\u201cCrie uma macro\u201d", ""),
        ("N\u00e3o crie uma macro", ""),
        ("Explique como adicionar uma macro", ""),
        ("Edite a planilha com macros e altere A1", ""),
        ("Crie uma macro e altere diretamente a celula A1", ""),
        ("Execute a macro existente", ""),
    ],
)
def test_current_user_intent(prompt, action):
    assert macro_action(prompt) == action


@pytest.mark.parametrize("fmt", ["xlsm", "xlsb"])
def test_nonmacro_reading_is_not_macro_authority(fmt):
    files = [{"id": "1", "name": "estoque." + fmt, "content": "linhas tabulares"}]
    for p in (
        "Resuma a planilha em PDF",
        "Converta estoque." + fmt + " para CSV",
        "Gere um relatorio das vendas",
        "Qual o total na planilha?",
        "Crie um DOCX com os totais",
    ):
        assert macro_plan(p, files, 1) is None
    assert table_question("Qual o total na planilha?", files)
    assert macro_plan("Como abrir um arquivo XLSB?", [], 0) is None
    assert macro_plan("Explique como editar celulas em XLSM", files, 1) is None
    assert not table_question("Qual o total? Gere um PDF.", files)
    for p in ("Altere a celula A1", "Reescreva a pasta inteira", "Preencha A2"):
        with pytest.raises(GeneratedFileError):
            macro_plan(p, files, 1)
    assert (
        macro_plan("Crie uma macro para exibir o total", files, 1)["output_format"]
        == fmt
    )
    assert macro_plan("Copie a planilha anexada", files, 1)["operation"] == "convert"
    with pytest.raises(GeneratedFileError):
        macro_plan("Crie uma macro", files, 2)
    with pytest.raises(GeneratedFileError):
        macro_plan("Crie uma macro", [dict(files[0], name="other.xlsx")], 1)


def test_publication_requires_exact_authority_operation_digest_source():
    prompt = "Copie a planilha anexada"
    md = dict(
        user_prompt=prompt, vba_request=dict(format="xlsb", action="copy", source="123")
    )
    authorize_write(md, "xlsb", "123", "hash", [])
    for args in (
        ({}, "xlsb", "123", "hash", []),
        (md, "xlsm", "123", "hash", []),
        (md, "xlsb", "999", "hash", []),
        (md, "xlsb", "123", "", []),
        (md, "xlsb", "123", "hash", [{"add_module": MODULE}]),
        (dict(md, user_prompt="Analise a planilha"), "xlsb", "123", "hash", []),
    ):
        with pytest.raises(GeneratedFileError):
            authorize_write(*args)


def test_quoted_edit_without_model():
    snapshot = inspect_document(book("xlsm"), "xlsm")
    complete = AsyncMock(side_effect=AssertionError("Unexpected generation"))
    edits = asyncio.run(
        propose_vba_edits(snapshot, 'Na macro, troque "Ola" por "Oi"', complete)
    )
    assert len(edits) == 1 and edits[0]["new_text"].strip() == 'MsgBox "Oi"'


def test_real_workbook_copy_only(tmp_path):
    path = os.environ.get("NEVE_TEST_VBA_WORKBOOK")
    if not path:
        pytest.skip("Opt-in read-only real workbook fixture")
    source = Path(path)
    name = tmp_path / ("copy" + source.suffix)
    digest = hashlib.sha256(source.read_bytes()).digest()
    shutil.copyfile(source, name)
    snapshot = inspect_document_path(name, source.suffix, None)
    result, _ = apply_document_edits(snapshot, [{"add_module": MODULE}])
    assert (
        hashlib.sha256(name.read_bytes()).digest()
        == hashlib.sha256(source.read_bytes()).digest()
        == digest
    )
    assert "Mensagens" in validate_document_output(result, source.suffix)["modules"]


def _functions(file, names, **scope):
    """Run real routing/tool functions without importing the live backend/database."""
    path = Path(__file__).parents[1] / "neveai" / file
    nodes = [
        n
        for n in ast.parse(path.read_text("utf-8")).body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        and n.name in names
        or isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id in names for t in n.targets)
    ]
    assert len(nodes) == len(names)
    exec(compile(ast.Module(nodes, type_ignores=[]), str(path), "exec"), scope)
    return scope


@pytest.mark.parametrize("fmt", ["xlsm", "xlsb"])
def test_publication_exact_copy_stale_wrong_owner_attachment(
    tmp_path, monkeypatch, fmt
):
    data = book(fmt)
    original = tmp_path / ("original." + fmt)
    original.write_bytes(data)
    record = SimpleNamespace(
        id="f", user_id="owner", path=original, filename=original.name, data={}
    )
    files = Mock(get_file_by_id=Mock(return_value=record))
    upload = Mock(return_value=SimpleNamespace(id="result", meta={}))
    monkeypatch.setitem(
        sys.modules, "neveai.models.files", SimpleNamespace(Files=files)
    )
    monkeypatch.setitem(
        sys.modules, "neveai.routers.files", SimpleNamespace(upload_file_handler=upload)
    )
    scope = _functions(
        "tools/builtin.py",
        {
            "create_downloadable_file",
            "_attached_edit_source",
            "_resolve_generated_file_format",
        },
        Path=Path,
        Request=object,
        asyncio=asyncio,
        json=json,
        io=io,
        MIME_TYPES=MIME_TYPES,
        GeneratedFileError=GeneratedFileError,
        UserModel=SimpleNamespace,
        UploadFile=SimpleNamespace,
    )
    metadata = dict(
        user_prompt="Copie a planilha anexada",
        files=[{"id": "f", "name": original.name}],
        vba_request=dict(source="f", action="copy", format=fmt),
    )
    sha = hashlib.sha256(data).hexdigest()

    def publish(user="owner", digest=sha):
        return json.loads(
            asyncio.run(
                scope["create_downloadable_file"](
                    "copia",
                    "",
                    fmt,
                    source_file_id="f",
                    source_sha256=digest,
                    edits="[]",
                    __user__={"id": user, "role": "user"},
                    __metadata__=metadata,
                    __request__=object(),
                    __chat_id__="c",
                    __message_id__="m",
                )
            )
        )

    result = publish()
    assert result["document_edit"]["validation"] == "exact_copy"
    assert upload.call_args.kwargs["file"].file.read() == data
    assert upload.call_args.kwargs["process"] is False
    for denied in (publish(digest="old"), publish(user="stranger")):
        assert "error" in denied
    metadata["files"] = []
    assert "error" in publish()
    assert upload.call_count == 1 and original.read_bytes() == data


@pytest.mark.parametrize("fmt", ["xlsb", "xlsm"])
def test_macro_inputs_retain_previous_tabular_payload_and_output_routing(fmt):
    resolve = _functions(
        "tools/builtin.py",
        {
            "_get_requested_generated_file_format",
            "_resolve_generated_file_format",
            "_get_attached_generated_file_format",
            "_DOTTED_ONLY_GENERATED_FORMATS",
            "_PLAIN_GENERATED_FORMATS",
            "GENERATED_FILE_FORMAT_PATTERN",
        },
        MIME_TYPES=MIME_TYPES,
        FORMAT_ALIASES=FORMAT_ALIASES,
        Path=Path,
        re=re,
    )["_resolve_generated_file_format"]
    filename = "estoque." + fmt
    user = SimpleNamespace(id="u", role="user")
    record = SimpleNamespace(
        id="a", user_id="u", filename=filename, path="source", meta={}
    )
    rows = "Produto,Unidades\nLapis,20"
    get_content = Mock(return_value=(rows, filename, {}))
    scope = _functions(
        "utils/middleware.py",
        {"_get_file_generation_source_payloads"},
        Path=Path,
        UserModel=object,
        Files=Mock(get_file_by_id=Mock(return_value=record)),
        _get_accessible_file_content=get_content,
        _read_native_file_generation_content=lambda path, fallback: fallback,
    )
    inputs = [{"id": "a", "name": filename}]
    read = scope["_get_file_generation_source_payloads"]
    for prompt, dest in (
        (f"Resuma {filename} em PDF", "pdf"),
        (f"Converta {filename} para CSV", "csv"),
        ("Resuma a planilha Excel em PDF", "pdf"),
        ("Qual o total na planilha?", "docx"),
    ):
        sources = read(inputs, user)
        assert sources[0]["content"] == rows
        assert macro_plan(prompt, sources, 1) is None
        assert (
            resolve("resultado", dest, {"files": inputs, "user_prompt": prompt})[1]
            == dest
        )
    assert get_content.call_count == 4
    metadata_only = read(inputs, user, macro_metadata_only=True)
    assert get_content.call_count == 4 and metadata_only[0]["content"] == ""
    with pytest.raises(GeneratedFileError):
        read(inputs, SimpleNamespace(id="other", role="user"), macro_metadata_only=True)


def test_natural_macro_requests_bypass_generic_model_planning():
    scope = _functions(
        "utils/middleware.py",
        {"_plan_attachment_file_generation"},
        asyncio=asyncio,
        Optional=Optional,
        UserModel=object,
        Request=object,
        _get_file_generation_source_payloads=Mock(),
        generate_chat_completion=AsyncMock(),
    )
    sources = [{"id": "a", "name": "estoque.xlsb", "content": ""}]
    scope["_get_file_generation_source_payloads"].return_value = sources
    fn = scope["_plan_attachment_file_generation"]
    plan = asyncio.run(
        fn(
            object(),
            {},
            object(),
            {},
            "Adicione uma macro VBA ao arquivo",
            sources,
            True,
        )
    )
    assert (plan["macro_action"], plan["output_format"], plan["edit_mode"]) == (
        "add",
        "xlsb",
        "patch",
    )
    scope["_get_file_generation_source_payloads"].return_value = []
    plan = asyncio.run(
        fn(
            object(),
            {},
            object(),
            {},
            "Crie uma planilha Excel com uma macro",
            [],
            True,
        )
    )
    assert plan["macro_action"] == "add" and plan["output_format"] == "xlsm"
    scope["generate_chat_completion"].assert_not_awaited()


SAP_PROMPT = "Quero que corrija a conex\u00e3o SAP da macro e me devolva corrigido"


_CHAIN = 'GetObject("SAPGUI").GetScriptingEngine.Children(0).Children(0)'
_DIRECT = f"Sub Summarize()\r\n    Dim focus As Object\r\n    Set focus = {_CHAIN} ' keep\r\n    Debug.Print focus.Info.User\r\nEnd Sub\r\n"
_LEGACY = f"Sub LegacyLogoff()\r\n    Dim old As Object\r\n    Set old = {_CHAIN}\r\n    old.FindById(\"wnd[0]\").Close\r\nEnd Sub\r\n"


@pytest.fixture(params=["xlsb", "xlsm"])
def renamed_sap_book(tmp_path, request):
    original = tmp_path / ("Renamed Inventory." + request.param)
    with ExcelFile.create_new(original) as wb:
        p = wb.vba_project()
        p.add_module("ReportA", _DIRECT + _LEGACY)
        p.add_module("ReportB", _DIRECT.replace("Summarize", "Totals").replace("focus", "channel"))
        p.add_module("Metadata", "Private Function NEVECONFIRMEDSESSION() As Object\r\nEnd Function\r\n")
        wb.save()
    return original


def test_sap_literal_plan_and_proposal_without_model(renamed_sap_book):
    from neveai.utils import sap_session_repair as sap

    original = renamed_sap_book
    fmt = original.suffix[1:]
    inputs = [{"id": "local-file", "name": original.name}]
    user = object()
    read = Mock(return_value=inputs)
    model = AsyncMock(side_effect=AssertionError("Unexpected model call"))
    planner = _functions(
        "utils/middleware.py", {"_plan_attachment_file_generation"},
        asyncio=asyncio, Optional=Optional, UserModel=object, Request=object,
        _get_file_generation_source_payloads=read, generate_chat_completion=model,
    )["_plan_attachment_file_generation"]
    plan = asyncio.run(planner(None, {}, user, {}, SAP_PROMPT, inputs, True))
    read.assert_called_once_with(inputs, user, macro_metadata_only=True)
    assert (plan["operation"], plan["edit_mode"], plan["output_format"],
            plan["macro_action"], plan["source_payloads"], plan["filename"]) == (
        "edit", "patch", fmt, sap.ACTION, inputs, original.name
    )
    snapshot = inspect_document_path(original, fmt, None)
    changes = asyncio.run(propose_vba_edits(snapshot, SAP_PROMPT, model))
    metadata = dict(user_prompt=SAP_PROMPT, vba_request=dict(
        source=inputs[0]["id"], format=fmt, action=sap.ACTION))
    def authorize(edits):
        authorize_write(metadata, fmt, inputs[0]["id"], snapshot.digest, edits)
    authorize(changes)
    for forged in ([], [{"repair": "other"}], [{"add_module": MODULE}]):
        with pytest.raises(GeneratedFileError):
            authorize(forged)
    with pytest.raises(GeneratedFileError, match="diverge"):
        apply_document_edits(snapshot, sap.operation("0" * 64, 2))
    with pytest.raises(GeneratedFileError, match="diverge"):
        apply_document_edits(snapshot, sap.operation(snapshot.digest, 3))
    output, report = apply_document_edits(snapshot, changes)
    assert report["changed_elements"] == 2
    dest = original.with_stem("result")
    dest.write_bytes(output)
    with ExcelFile(original) as before, ExcelFile(dest) as after:
        a, b = before.vba_modules(), after.vba_modules()
        assert {n for n in a if a[n] != b[n]} == {"ReportA", "ReportB"}
        assert _LEGACY in b["ReportA"]
        helpers = []
        for name in ("ReportA", "ReportB"):
            body, helper = b[name].split("\r\nPrivate Function ")
            fn = helper.split("(")[0]
            assert body.replace(fn + "()", _CHAIN) == a[name]
            assert "vbDefaultButton2" in helper and "engine.ActiveSession" in helper
            assert "engine.Connections.Count <> 1" in helper
            helpers.append(fn.lower())
        assert len(set(helpers + ["neveconfirmedsession"])) == 3
    with pytest.raises(GeneratedFileError, match="somente a pasta XLSB"):
        macro_plan(SAP_PROMPT, [], 0)
    with pytest.raises(GeneratedFileError, match="credenciais"):
        macro_plan(SAP_PROMPT + " e altere o login", inputs, 1)
    assert not macro_action('Explique "' + SAP_PROMPT + '"')
    model.assert_not_awaited()


def test_sap_original_bytes(tmp_path):
    path = os.environ.get("NEVE_TEST_SAP_WORKBOOK")
    if not path:
        pytest.skip("Opt-in read-only reviewed XLSB")
    original = Path(path)
    fmt = original.suffix[1:]
    snapshot = inspect_document_path(original, fmt, None)
    model = AsyncMock(side_effect=AssertionError("Unexpected model call"))
    changes = asyncio.run(propose_vba_edits(snapshot, SAP_PROMPT, model))
    output, report = apply_document_edits(snapshot, changes)
    # Compare actual payloads (including workbook.bin), independently of writer hashes.
    before, after = entries(snapshot.data), entries(output)
    assert before.keys() == after.keys()
    assert [k for k in before if before[k] != after[k]] == ["xl/vbaProject.bin"]
    assert report["output_sha256"] == hashlib.sha256(output).hexdigest()
    assert validate_document_output(output, fmt)["modules"]
    saved = tmp_path / original.name
    saved.write_bytes(output)
    with ExcelFile(original) as a, ExcelFile(saved) as b:
        old, new = a.vba_modules(), b.vba_modules()
        assert old.keys() == new.keys()
        count = 0
        for name, source in old.items():
            if source == new[name]:
                continue
            body, helper = re.split(r"\r?\nPrivate Function (?=NeveConfirmedSession\d*\()", new[name])
            new_lines = body.splitlines()
            old_lines = source.splitlines()
            assert len(old_lines) == len(new_lines)
            for left, right in zip(old_lines, new_lines):
                if left == right:
                    continue
                assert _CHAIN in left and right == left.replace(_CHAIN, helper.split("(")[0] + "()")
                count += 1
            assert "engine.ActiveSession" in helper
            assert not any(s in helper.lower() for s in ("findbyid", "openconnection", "createsession", ".close"))
        assert count == report["changed_elements"] > 0
    assert original.read_bytes() == snapshot.data
    assert hashlib.sha256(snapshot.data).hexdigest() == report["source_sha256"]
    model.assert_not_awaited()


@pytest.mark.parametrize("ambiguous,reason", [
    (_DIRECT.replace("Children(0)", "Children(1)"), "indices"),
    (_DIRECT.replace("    Set focus", "    On Error Resume Next\r\n    Set focus"), "variavel local"),
    (_DIRECT.replace("Dim focus As Object", "Dim other As Object"), "variavel local"),
    (_DIRECT.replace("Debug.Print focus.Info.User", "Call Process(focus)"), "Uso indireto"),
    (_DIRECT.replace("Debug.Print focus.Info.User", 'focus.FindById("wnd[0]").Close'), "ciclo de vida"),
    (_DIRECT.replace("Debug.Print focus.Info.User", "Call LegacyLogoff"), "ciclo de vida"),
    ("#If VBA7 Then\r\n" + _DIRECT + "#End If\r\n", "compilacao condicional"),
    (_DIRECT.replace("Set focus", "If flag Then Set focus"), "indices"),
])
def test_sap_ambiguous_rejects_whole_project(ambiguous, reason):
    from neveai.utils import sap_session_repair as sap

    with pytest.raises(sap.SapRepairError, match=reason):
        sap.repairs({"Good": _DIRECT, "Other": ambiguous}, {"Good", "Other"})


def test_sap_ignores_noncode_and_refuses_lifecycle_only_or_protected():
    from neveai.utils import sap_session_repair as sap

    fake = "Sub Display()\r\n    ' " + _CHAIN + '\r\n    MsgBox "GetScriptingEngine"\r\nEnd Sub\r\n'
    with pytest.raises(sap.SapRepairError, match="Nenhum vinculo"):
        sap.repairs({"One": fake, "Two": _LEGACY}, {"One", "Two"})
    with pytest.raises(sap.SapRepairError, match="gravavel"):
        sap.repairs({"One": _DIRECT}, set())


def test_document_plan_error_does_not_expose_unexpected_exceptions():
    safe = _functions("utils/middleware.py", {"_file_plan_error"})["_file_plan_error"]
    for sap in (True, False):
        assert "secret" not in safe(RuntimeError("secret"), sap)
        assert safe(GeneratedFileError("Reanexe a pasta."), sap) == "Reanexe a pasta."


@pytest.mark.parametrize("fmt", ["xlsb", "xlsm"])
@pytest.mark.parametrize("prompt", [
    "Melhore a macro por completo", "Melhore a macro em Excel", "Deixe a macro mais r\u00e1pida",
    "Essa macro precisa ficar mais r\u00e1pida", "Preciso que otimize o anexo inteiro",
    "Refactor the entire workbook", "Edite a macro inteira",
])
def test_unspecified_workbook_edit_asks_without_model_or_artifact(prompt, fmt):
    from neveai.utils.document_edit_intent import EditClarification, enforce_attachment_plan

    files = [{"id": "example", "name": f"Inventario.{fmt}"}]
    user = object()
    read, model = Mock(return_value=files), AsyncMock(side_effect=AssertionError("unexpected generation"))
    scope = _functions("utils/middleware.py", {"_plan_attachment_file_generation", "_document_dialogue"},
                       add_or_update_system_message=lambda text, msgs, append: [dict(role="system", content=text), *msgs],
                       asyncio=asyncio, Optional=Optional, UserModel=object, Request=object,
                       _get_file_generation_source_payloads=read, generate_chat_completion=model)
    expected = ("Qual rotina da macro deve mudar e qual resultado voc\u00ea espera? "
                "Se deseja um relat\u00f3rio separado, indique o formato.")
    with pytest.raises(EditClarification) as err:
        asyncio.run(scope["_plan_attachment_file_generation"](None, {}, user, {}, prompt, files, True))
    assert str(err.value) == expected
    read.assert_called_once_with(files, user, macro_metadata_only=True)
    model.assert_not_awaited()
    with pytest.raises(EditClarification) as fallback:
        enforce_attachment_plan(prompt, files, {"operation": "create", "filename": "Fake.docx", "output_format": "docx"})
    assert str(fallback.value) == expected
    user_turn = {"role": "user", "content": prompt}
    assert fallback.value.dialogue_context == err.value.dialogue_context
    dialogue = scope["_document_dialogue"]([user_turn], err.value.dialogue_context)
    assert dialogue[-1] == user_turn
    assert expected not in dialogue[0]["content"]
    assert err.value.dialogue_context in dialogue[0]["content"] and "not a script" in dialogue[0]["content"]


@pytest.mark.parametrize("prompt,dest", [
    ("Leia a planilha anexa e prepare um resumo em PDF.", "pdf"),
    ("Com base na planilha anexa, fa\u00e7a um relat\u00f3rio em PDF.", "pdf"),
    ("Converta a planilha do Excel para CSV", "csv"),
    ("Exporte como XLSX", "xlsx"),
    ("Gere um relatorio das vendas", ""),
])
def test_workbook_derivative_reads_content_and_enforces_explicit_target(prompt, dest):
    from neveai.utils.document_edit_intent import enforce_attachment_plan, output_destination

    files = [{"id": "source", "name": "Base.xlsb", "content": "Cidade,Vendas\nNatal,3"}]
    assert output_destination(prompt) == dest
    read, user = Mock(return_value=files), object()
    scope = _functions("utils/middleware.py", {"_plan_attachment_file_generation"},
                       asyncio=asyncio, Optional=Optional, UserModel=object, Request=object,
                       _get_file_generation_source_payloads=read, get_task_model_id=Mock(),
                       FILE_GENERATION_OUTPUT_FORMATS=["docx","pdf","csv","xlsx"], json=json,
                       TASKS=SimpleNamespace(FUNCTION_CALLING="plan"), log=Mock(),
                       generate_chat_completion=AsyncMock(side_effect=ValueError("planner unavailable")),
                       _build_file_generation_fallback_plan=Mock(return_value=dict(
                           operation="create", output_format="docx", filename="Resultado.docx")))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(TASK_MODEL=None))))
    plan = asyncio.run(scope["_plan_attachment_file_generation"](request, {"model":"model"}, user, {}, prompt, files, True))
    read.assert_called_once_with(files, user)
    scope["generate_chat_completion"].assert_awaited_once()
    enforce_attachment_plan(prompt, files, plan)
    assert plan["output_format"] == (dest or "docx")
    assert plan["filename"].endswith("." + (dest or "docx"))


@pytest.mark.parametrize("ready,broken,expected", [
    (False, False, "Sem original"),
    (True, False, "Copia criada e verificada sem executar macros. Revise as rotinas antes de usar"),
    (True, True, "C\u00f3pia verificada, mas o anexo n\u00e3o foi confirmado."),
])
def test_sap_reply_never_asks_model(ready, broken, expected):
    publish = AsyncMock(side_effect=RuntimeError("private detail") if broken else None)
    emit, metadata = AsyncMock(), {}
    finish = _functions("utils/middleware.py", {"_finish_static_sap_repair"},
                        publish_pending_generated_files=publish, log=Mock())["_finish_static_sap_repair"]
    asyncio.run(finish(metadata, emit, ready, "Sem original"))
    assert metadata["skip_llm"] and publish.await_count == int(ready)
    replace, done = [call.args[0] for call in emit.await_args_list]
    assert replace["type"] == "replace" and expected == replace["data"]["content"]
    assert done["data"] == dict(done=True, content=replace["data"]["content"])
