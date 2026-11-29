import asyncio
import io
import hashlib
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest
from pyopenvba import ExcelFile

from neveai.utils import vba_function_review as review
from neveai.utils.document_edit_intent import EditClarification, enforce_attachment_plan
from neveai.utils.document_edits import apply_document_edits, inspect_document
from neveai.utils.generated_files import GeneratedFileError
from neveai.utils.macro_workbooks import (
    PROJECT, authorize_write, macro_plan, propose_vba_edits, review_vba_function,
)

TARGET = "functionLogonSAP"
READ = "Revise a função " + TARGET
PATCH = "Revise e corrija a função " + TARGET
DIRECTIVE = "    On Error Resume Next\r\n"
PRIVATE = "PRIVATE_SYNTHETIC_MARKER"
FUNCTION = ("Private Function functionLogonSAP() As Boolean\r\n" + DIRECTIVE * 3
            + f'    Debug.Print "{PRIVATE}"\r\n    functionLogonSAP = True\r\nEnd Function\r\n')
NEIGHBOR = "Sub Other()\r\n" + DIRECTIVE * 2 + "End Sub\r\n"


@pytest.fixture(params=["xlsb", "xlsm"])
def workbook(tmp_path, request):
    path = tmp_path / ("fixture." + request.param)
    with ExcelFile.create_new(path) as wb:
        project = wb.vba_project()
        project.add_module("Local", FUNCTION + NEIGHBOR)
        project.add_module("OtherModule", NEIGHBOR.replace("Other()", "More()"))
        wb.save()
    return path, request.param


def parts(raw):
    with ZipFile(io.BytesIO(raw)) as z:
        return {n: z.read(n) for n in z.namelist()}


def test_confirmation_roundtrip(workbook, tmp_path):
    path, fmt = workbook
    raw = path.read_bytes()
    snapshot = inspect_document(raw, fmt)
    files = [{"id": "fixture", "name": path.name}]
    with pytest.raises(EditClarification):
        macro_plan("Melhore a macro por completo", files, 1)
    pending = dict(kind=review.OP, source_id="fixture", sha256=snapshot.digest, target=TARGET)
    read = review.resolve_confirmation("sim", pending, "fixture", snapshot.digest)
    patch = review.resolve_confirmation("pode revisar e corrigir", pending, "fixture", snapshot.digest)
    model = AsyncMock(side_effect=AssertionError("source sent to model"))
    for prompt, readonly in [(read, True), (patch, False)]:
        plan = macro_plan(prompt, files, 1)
        enforce_attachment_plan(prompt, files, plan)
        assert (plan["macro_action"], plan["review_target"], plan["review_only"]) == ("edit", TARGET.lower(), readonly)
    result = review_vba_function(snapshot, TARGET)
    assert PRIVATE not in str(result) and "supressão" in result["summary"]
    with pytest.raises(EditClarification, match="Rotina localizada") as read_result:
        asyncio.run(propose_vba_edits(snapshot, read, model))
    assert PRIVATE not in str(read_result.value)
    ops = asyncio.run(propose_vba_edits(snapshot, patch, model))
    assert ops == result["proposal"] == review.operation(snapshot.digest, TARGET.lower(), 2)
    model.assert_not_awaited()
    def auth(prompt, operations):
        authorize_write(dict(user_prompt=prompt, vba_request=dict(source="fixture", action="edit", format=fmt)),
                        fmt, "fixture", snapshot.digest, operations)
    auth(patch, ops)
    for bad_prompt in (read, "sim", "Revise e corrija a função Other", "Edite a macro VBA"):
        with pytest.raises(GeneratedFileError):
            auth(bad_prompt, ops)
    for forged in ([dict(ops[0], source_sha256="0"*64)], [dict(ops[0], changed_lines=1)], [dict(ops[0], extra=True)]):
        with pytest.raises(GeneratedFileError):
            apply_document_edits(snapshot, forged)
    with pytest.raises(GeneratedFileError):
        auth(patch, [{"id": "vba:Local:2", "new_text": "' anything"}])
    output, receipt = apply_document_edits(snapshot, ops)
    assert receipt["validation"] == "vba_roundtrip" and receipt["changed_elements"] == 2
    assert "Diretivas repetidas removidas: 2." in review.verified_summary(result, ops, receipt)
    with pytest.raises(GeneratedFileError):
        review.verified_summary(result, [dict(ops[0], target="other")], receipt)
    assert path.read_bytes() == raw and parts(raw).keys() == parts(output).keys()
    assert {k for k,v in parts(output).items() if v != parts(raw)[k]} == {PROJECT}
    dest = tmp_path / ("copy." + fmt)
    dest.write_bytes(output)
    with ExcelFile(path) as before, ExcelFile(dest) as after:
        expected = dict(before.vba_modules())
        expected["Local"] = expected["Local"].replace(DIRECTIVE * 3, DIRECTIVE, 1)
        assert expected == after.vba_modules()
    updated = inspect_document(output, fmt)
    assert not review_vba_function(updated, TARGET)["proposal"]
    with pytest.raises(EditClarification, match="Não identifiquei"):
        asyncio.run(propose_vba_edits(updated, patch, model))


def test_refuses_ambiguous_or_missing_target_and_no_permissions_by_guess():
    with pytest.raises(GeneratedFileError, match="ambíguo"):
        review.inspect({"One": FUNCTION, "Two": FUNCTION}, {"One", "Two"}, TARGET)
    with pytest.raises(GeneratedFileError, match="não encontrada"):
        review.inspect({"One": f"' Function {TARGET}()\r\n" + NEIGHBOR}, {"One"}, TARGET)
    for src, writable in [(FUNCTION, set()), ("#If WIN64 Then\r\n"+FUNCTION+"#End If\r\n", {"M"}),
                          (FUNCTION.replace("    Debug.Print", "again: Debug.Print"), {"M"})]:
        _, changes, count = review.inspect({"M": src}, writable, TARGET)
        assert not changes and not count
    pending = dict(kind=review.OP, target=TARGET, sha256="a"*64, source_id="1")
    for text, source, digest in [("sim", "2", "a"*64), ("sim", "1", "b"*64),
                                 ("sim e execute o login", "1", "a"*64)]:
        assert review.resolve_confirmation(text, pending, source, digest) is None
    for prompt in ("sim", "Não revise a função X", READ + " e execute o SAP", 'Exemplo: "' + PATCH + '"'):
        assert review.request(prompt) is None


def test_local_declarations_only_no_private_values_or_behavior_rewrites():
    assert review.request("Sim, pode revisar functionLogonSAP") == (TARGET.lower(), False)
    decls = ("    Dim obsolete As String\r\n    Dim keep As String\r\n"
             "    Dim instance As New Object\r\n")
    src = FUNCTION.replace(DIRECTIVE * 3, decls + "    Debug.Print keep\r\n")
    summary, modules, count = review.inspect({"M": src}, {"M"}, TARGET)
    assert PRIVATE not in summary and count == 1
    assert modules == {"M": src.replace("    Dim obsolete As String\r\n", "", 1)}
    for mention in ("Debug.Print Obsolete", "Call consume(obsolete)", "' obsolete may be used by a debugger"):
        referenced = src.replace("Debug.Print keep", mention + "\r\n    Debug.Print keep")
        assert not review.inspect({"M": referenced}, {"M"}, TARGET)[1]


def test_explicit_variant_edits_only_full_physical_declarations():
    src = ("Sub Work()\r\n\tDim  Abc \t\r\nDim typed$\r\nDim a, b\r\nDim arr()\r\n"
           "Dim commented ' note\r\n'Dim fake\r\nRem Dim fake\r\n"
           "Debug.Print \"Dim Abc\": Debug.Print _\r\n  \"text\"\r\n"
           "Dim _\r\ncontinued\r\nDim conflict\r\nDebug.Print conflict$\r\nEnd Sub\r\n"
           "Sub Neighbor()\r\nDim outside\r\nEnd Sub\r\n")
    msg, changes, n = review.inspect({"M": src}, {"M"}, "Work")
    assert n == 1 and "Variant" in msg
    assert changes == {"M": src.replace("Abc \t", "Abc As Variant \t", 1)}
    assert review.inspect(changes, {"M"}, "Work")[2] == 0
    assert review.inspect({"M": src}, set(), "Work")[2] == 0


@pytest.mark.parametrize("prefix", ["DefInt A-Z", " defLngPtr A-Z", "DefLngLng Q", "DefDec B",
                                     "10 DefObj A-Z", "DefVar A-Z", "#Const F = True"])
def test_any_module_default_or_conditional_blocks_variants(prefix):
    src = "Sub Work()\nDim plain\nEnd Sub\n" + prefix + "\n"
    assert review.inspect({"M": src}, {"M"}, "Work")[2] == 0


@pytest.mark.parametrize("src", [
    "Sub Work(arg As String)\nDim arg\nEnd Sub",
    "Sub Work()\nDim x\nDim _\n x As String\nEnd Sub",
    "Sub Work()\nIf flag Then _\n Dim x\nEnd Sub",
    "Sub Work()\nDim x\nEnd Sub: Sub Other()\nDim y\nEnd Sub",
])
def test_ambiguous_or_continued_variant_is_never_rewritten(src):
    assert not review.inspect({"M": src}, {"M"}, "Work")[1]


@pytest.mark.skipif(not os.environ.get("NEVE_VBA_VARIANT_FIXTURE"), reason="Opt-in disposable native XLSB check")
def test_disposable_original_native_variant():
    with TemporaryDirectory(prefix="neve-review-fixture-") as d:
        _check_disposable_original(Path(d))


def _check_disposable_original(tmp_path):
    original = Path(os.environ["NEVE_VBA_VARIANT_FIXTURE"])
    local = tmp_path / "source.xlsb"
    shutil.copyfile(original, local)
    raw = local.read_bytes()
    before_hash = hashlib.sha256(raw).hexdigest()
    with ExcelFile(local) as wb:
        sources = dict(wb.vba_modules())
    snapshot = inspect_document(raw, "xlsb")
    candidates = {m[2] for src in sources.values() for line in src.splitlines()
                  if (m := review.HEADER.match(review._masked(line)))}
    target_count = review_vba_function(snapshot, TARGET)["proposal"]
    for target in sorted(candidates, key=str.casefold):
        try:
            summary, expected, count = review.inspect(sources, set(sources), target)
        except GeneratedFileError:
            continue
        if not count or "Variant" not in summary:
            continue
        preview = review_vba_function(snapshot, target)
        if preview["proposal"]:
            break
    else:
        pytest.fail("No writable exact procedure with an implicit Variant")
    prompt = "Revise e corrija a função " + target
    ops = asyncio.run(propose_vba_edits(snapshot, prompt, AsyncMock(side_effect=AssertionError("model call"))))
    authorize_write(dict(user_prompt=prompt, vba_request=dict(source="fixture", format="xlsb", action="edit")),
                    "xlsb", "fixture", snapshot.digest, ops)
    out, receipt = apply_document_edits(snapshot, ops)
    dest = tmp_path / "copy.xlsb"
    dest.write_bytes(out)
    with ExcelFile(dest) as wb:
        same_modules = wb.vba_modules() == {**sources, **expected}
    assert same_modules and len(expected) == 1
    mod = next(iter(expected))
    before, after = sources[mod].splitlines(keepends=True), expected[mod].splitlines(keepends=True)
    valid_edits = len(before) == len(after) and all(
        (m := review.BARE_DIM.fullmatch(a)) and b == m[1]+m[2]+" As Variant"+m[3]+(m[4] or "")
        for a,b in zip(before, after) if a != b)
    assert valid_edits and sum(a != b for a,b in zip(before,after)) == count
    old, new = parts(raw), parts(out)
    assert old.keys() == new.keys() and {k for k in old if old[k] != new[k]} == {PROJECT}
    assert receipt["validation"] == "vba_roundtrip" and receipt["changed_elements"] == count
    assert receipt["source_sha256"] == before_hash == hashlib.sha256(original.read_bytes()).hexdigest()
    assert receipt["output_sha256"] == hashlib.sha256(out).hexdigest() != before_hash
    print(review.verified_summary(preview, ops, receipt))
    print(f"Native verified: {count} implicit Variant declarations made explicit, one procedure; "
          f"{len(old)-1} other package parts unchanged. Named login proposal: {bool(target_count)}.")
