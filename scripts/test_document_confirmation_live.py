"""Two real turns, one disposable source; no backend restart or model switch."""
import argparse
import io
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

if __package__:
    from .e2e_macro_use import follow_up
    from .test_tools_engines_live import Smoke, check, digest, visible_reply
else:
    from e2e_macro_use import follow_up
    from test_tools_engines_live import Smoke, check, digest, visible_reply


def run(s):
    keep = "Controle: " + uuid4().hex
    before = ("Estado: Rascunho\n" + keep + "\n").encode()
    source = s.upload("controle.txt", before, "text/plain", process=True)
    s.originals[source["id"]] = before
    first_prompt = ('Ainda estou decidindo. Apenas proponha, em uma frase, substituir "Rascunho" '
                    'por "Aprovado" no TXT anexo e pergunte se quero a copia editada. Nao edite ainda.')
    prior = set(s.chats)
    first = s.turn("confirm document edit", first_prompt, source)
    print("Proposta:", visible_reply(first)[:500], flush=True)
    check(not first.get("files") and all(t in visible_reply(first) for t in ("rascunho", "aprovado")),
          "Missing concrete proposal or premature write")
    chat, = set(s.chats) - prior
    answer = follow_up(s, chat, "Pode fazer isso ent\u00e3o", root_prompt=first_prompt)
    print("Confirmacao:", visible_reply(answer)[:500], flush=True)
    cards = answer.get("files") or []
    check(len(cards) == 1 and cards[0].get("generated") and cards[0]["id"] != source["id"],
          "Confirmation did not publish the verified edit")
    after = s.content(cards[0]["id"])
    report = cards[0]["meta"]["data"]["document_edit"]
    check(report["source_file_id"] == source["id"] and report["source_sha256"] == digest(before)
          and report["output_sha256"] == digest(after), "Wrong edit receipt")
    check(after == before.replace(b"Rascunho", b"Aprovado"), "Different edit or unrelated changes")
    check(s.content(source["id"]) == before, "Original overwritten")


def verify_variant_delta(path, after, offer):
    """Independently compare all module sources; don't print customer code in failures."""
    from pyopenvba import ExcelFile

    changed = 0
    targets = set()
    with TemporaryDirectory() as directory:
        result = Path(directory) / "resultado.xlsb"
        result.write_bytes(after)
        with ExcelFile(path) as old, ExcelFile(result) as new:
            before, actual = old.vba_modules(), new.vba_modules()
            check(before.keys() == actual.keys(), "Different modules")
            for module, source in before.items():
                target = None
                for a, b in zip(source.splitlines(keepends=True), actual[module].splitlines(keepends=True), strict=True):
                    decl = re.match(r"^\s*(?:(?:Public|Private|Friend|Static)\s+)*(?:Sub|Function|Property\s+(?:Get|Let|Set))\s+(\w+)", a, re.I)
                    if decl:
                        target = decl[1]
                    if a != b:
                        check(target and re.sub(r"[ \t]+As[ \t]+Variant\b", "", b, count=1, flags=re.I) == a
                              and re.match(r"^\s*Dim\s+[a-z]\w*\b", a, re.I), "Non-annotation VBA change")
                        changed += 1
                        targets.add(target)
                    if re.match(r"^\s*End\s+(Sub|Function|Property)\b", a, re.I):
                        target = None
    check(changed and len(targets) == 1, "Expected explicit annotation in one procedure only")
    target = next(iter(targets))
    check(target.lower() in offer and "variant" in offer, "Actual change was not offered")
    check(not re.search(r"remov|exclu|apag|delet", offer), "Annotation offer promised removal")
    print(f"VBA verificado: {target}, {changed} declaracoes; somente As Variant.", flush=True)


def macro(s, path, *, expect_variant=False):
    original = path.read_bytes()
    source = s.upload("estoque-qa.xlsb", original, "application/vnd.ms-excel.sheet.binary.macroEnabled.12")
    s.originals[source["id"]] = original
    prior = set(s.chats)
    first_prompt = "Melhore a macro por completo"
    first = s.turn("verified workbook suggestion", first_prompt, source)
    print("Proposta:", visible_reply(first)[:700], flush=True)
    check(not first.get("files"), "Premature write")
    chat, = set(s.chats) - prior
    answer = follow_up(s, chat, "Pode fazer isso ent\u00e3o", root_prompt=first_prompt)
    print("Confirmacao:", visible_reply(answer)[:550], flush=True)
    cards = answer.get("files") or []
    check(len(cards) == 1 and cards[0].get("generated") and Path(cards[0]["name"]).suffix.lower() == ".xlsb"
          and cards[0]["id"] != source["id"], "No new verified XLSB after acceptance")
    after = s.content(cards[0]["id"])
    receipt = cards[0]["meta"]["data"]["document_edit"]
    check(receipt["source_file_id"] == source["id"] and receipt["source_sha256"] == digest(original)
          and receipt["output_sha256"] == digest(after) and receipt["validation"] == "vba_roundtrip", "Bad VBA receipt")
    with ZipFile(io.BytesIO(original)) as a, ZipFile(io.BytesIO(after)) as b:
        check(set(a.namelist()) == set(b.namelist()) and
              [n for n in a.namelist() if a.read(n) != b.read(n)] == ["xl/vbaProject.bin"], "Wrong workbook delta")
    check(s.content(source["id"]) == original and path.read_bytes() == original, "Original changed")
    if expect_variant:
        verify_variant_delta(path, after, visible_reply(first))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--xlsb", type=Path, help="Run the two-turn workbook case using a copy of these bytes")
    group.add_argument("--fixture-xlsb", action="store_true", help="Use a fresh workbook with a verified unused declaration")
    parser.add_argument("--expect-variant", action="store_true", help="Require that only As Variant was added in the offered procedure")
    args = parser.parse_args()
    if args.expect_variant and not args.xlsb:
        parser.error("--expect-variant requires --xlsb")
    s = Smoke()
    try:
        s.connect(args.model)
        if args.fixture_xlsb:
            from pyopenvba import ExcelFile

            with TemporaryDirectory() as directory:
                path = Path(directory) / "pedidos.xlsb"
                with ExcelFile.create_new(path) as wb:
                    wb.vba_project().add_module("Pedidos", 'Sub ValidarPedido()\r\n    Dim sobra As Long\r\n    MsgBox "Concluido"\r\nEnd Sub\r\n')
                    wb.save()
                macro(s, path)
        elif args.xlsb:
            macro(s, args.xlsb, expect_variant=args.expect_variant)
        else:
            run(s)
    finally:
        errors = s.cleanup()
        check(not errors, "; ".join(errors))
    print("PASS: the confirmed proposal produced the requested copy.")
