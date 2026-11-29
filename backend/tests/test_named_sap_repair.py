"""Named SAP repair must follow the selected VBA entry point, never its neighbours."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from pyopenvba import ExcelFile

from neveai.utils import macro_workbooks as vba, sap_session_repair as sap
from neveai.utils.document_edits import apply_document_edits, inspect_document_path
from neveai.utils.generated_files import GeneratedFileError


PROMPT = "Melhore a macro de EAST, só corrija as conexões dela SAP e o caminho que ela faz"
RHS = 'GetObject("SAPGUI").GetScriptingEngine.Children(0).Children(0)'
BUTTON = """Sub ButtonEAST()
    Call OpenSAP
    Application.Wait (Now + TimeValue("0:00:07"))
    Call LogonSAP
    Call UpdateEAST
    Call LogoffSAP
    Call Backup
End Sub
"""
WORKER = f"""Sub UpdateEAST()
    Dim s As Object
    Set s = {RHS}
    Debug.Print s.Info.User
End Sub
"""
LIFECYCLE = "".join(f"Sub {name}()\nEnd Sub\n" for name in ["OpenSAP", "LogonSAP", "LogoffSAP", "Backup"])
NEIGHBOUR = WORKER.replace("EAST", "WEST")


@pytest.mark.parametrize("prompt,expected", [
    (PROMPT, ("east", True)),
    ('Na rotina "East", ajuste a conexão com o SAP', ("east", False)),
    ("Corrija o fluxo e as sessões SAP na macro de East", ("east", True)),
    ("Repare a sessão do SAP da Sub UpdateEast.", ("updateeast", False)),
    ("Não " + PROMPT, None),
    ('Explique "' + PROMPT + '"', None),
    (PROMPT + " e altere as credenciais", None),
    (PROMPT + " e exporte em PDF", None),
    (PROMPT + " sem fazer mudanças", None),
    ("Corrija o caminho da pasta da macro EAST", None),
])
def test_named_scope(prompt, expected):
    assert sap.named_request(prompt) == expected
    if expected:
        assert vba.macro_action(prompt) == sap.ACTION


@pytest.mark.parametrize("fmt", ["xlsb", "xlsm"])
def test_scoped_roundtrip(tmp_path, fmt):
    path = tmp_path / ("Input." + fmt)
    with ExcelFile.create_new(path) as wb:
        wb.vba_project().add_module("Stock", BUTTON + WORKER + NEIGHBOUR + LIFECYCLE)
        wb.save()
    before = path.read_bytes()
    snap = inspect_document_path(path, fmt, None)
    model = AsyncMock(side_effect=AssertionError("unexpected LLM call"))
    ops = asyncio.run(vba.propose_vba_edits(snap, PROMPT, model))
    meta = dict(user_prompt=PROMPT, vba_request=dict(action=sap.ACTION, format=fmt, source="one"))
    vba.authorize_write(meta, fmt, "one", snap.digest, ops)
    for mod in [dict(workflow=False), dict(target="west"), dict(source_sha256=""), dict(bindings=True)]:
        with pytest.raises(GeneratedFileError):
            vba.authorize_write(meta, fmt, "one", snap.digest, [{**ops[0], **mod}])
    output, receipt = apply_document_edits(snap, ops)
    result = tmp_path / ("Result." + fmt)
    result.write_bytes(output)
    with ExcelFile(result) as wb:
        text = wb.vba_modules()["Stock"].replace("\r\n", "\n")
        assert "Call UpdateEAST\n    Call Backup" in text
        assert "Call LogoffSAP" not in text and "Call OpenSAP" not in text
        assert NEIGHBOUR in text and LIFECYCLE in text and "engine.ActiveSession" in text
    assert receipt["source_sha256"] == snap.digest and path.read_bytes() == before
    model.assert_not_awaited()


@pytest.mark.parametrize("source,target,flow", [
    (WORKER + NEIGHBOUR, "eas", False),  # no substring guesses
    (WORKER + WORKER.replace("Update", "Another"), "east", False),
    (BUTTON.replace("Call LogoffSAP", "If flag Then Call LogoffSAP") + WORKER + LIFECYCLE, "east", True),
    (BUTTON + WORKER + LIFECYCLE + "Sub Another()\nCall UpdateEAST\nEnd Sub", "east", True),
])
def test_ambiguous_or_nonisolated_scope(source, target, flow):
    with pytest.raises(sap.SapRepairError):
        sap.repairs({"Stock": source}, {"Stock"}, target, flow)


def test_session_only_does_not_remove_button_sequence():
    result, n = sap.repairs({"Stock": BUTTON + WORKER + NEIGHBOUR + LIFECYCLE}, {"Stock"}, "east", False)
    assert n == 1 and BUTTON in result["Stock"] and NEIGHBOUR in result["Stock"]
