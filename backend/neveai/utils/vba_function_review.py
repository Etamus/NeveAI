"""Local, exact-procedure review. Findings and edit receipts contain no VBA source."""

import re
import unicodedata
from collections import Counter

from neveai.utils.generated_files import GeneratedFileError

OP = "review_vba_procedure"
ID = r"[a-z][a-z0-9_]{0,254}"
FLAGS = re.I | re.ASCII
HEADER = re.compile(rf"(?:(?:Public|Private|Friend|Static)\s+)*(Sub|Function|Property\s+(?:Get|Let|Set))\s+({ID})(?=[ \t(%!#$@&:^]|$)", FLAGS)
END = re.compile(r"End\s+(Sub|Function|Property)", FLAGS)
TOKENS = re.compile(r'''"(?:[^"]|"")*(?:"|$)|'.*$''')
BARE_DIM = re.compile(rf"([ \t]*Dim[ \t]+)({ID})([ \t]*)(\r\n|\n|\r)?", FLAGS)
DEFAULT_OR_CONDITIONAL = re.compile(r"(?:^|:)\s*(?:\d+[ \t]+)?(?:Def[a-z]+\b|#\s*[a-z])", FLAGS)


def _explicit_variants(lines, code, start, end):
    """Collect edits before changing anything. Unrelated continued statements are fine."""
    continued = [bool(re.search(r"[ \t]_$", line.rstrip())) for line in lines]
    statements = []
    text = ""
    for i, physical in enumerate(code):
        text += " " + (physical.removesuffix("_") if continued[i] else physical)
        if not continued[i]:
            statements.append((i, text.strip()))
            text = ""
    if (text.strip() or (start and continued[start-1]) or continued[start] or continued[end-1]
            or any(DEFAULT_OR_CONDITIONAL.search(s) for s in code)
            or any(DEFAULT_OR_CONDITIONAL.search(s) for _, s in statements)
            or any(":" in s and any(HEADER.match(p.strip()) or END.fullmatch(p.strip()) for p in s.split(":"))
                   for _, s in statements)):
        return {}
    # A declaration can also appear after a label/colon, in an argument list, or
    # in a multiline Dim. Veto collisions rather than attempting type inference.
    declarations = Counter()
    typed_refs = set()
    for i, statement in statements:
        if not start <= i <= end:
            continue
        if re.search(r"(?:^|:)\s*(?:\d+\s+)?(?:End\s+(?:Sub|Function|Property)|(?:(?:Public|Private|Static|Friend)\s+)*(?:Sub|Function|Property))\b", statement, FLAGS) and i not in {start, end}:
            return {}
        typed_refs.update(m[1].lower() for m in re.finditer(rf"\b({ID})[%&!#$@^]", statement, FLAGS))
        for part in statement.split(":"):
            if i == start or re.match(r"\s*(?:\d+\s+)?(?:Dim|Const|Static|Private|Public|ReDim)\b", part, FLAGS):
                declarations.update(word.lower() for word in re.findall(ID, part, FLAGS))
    edits = {}
    for i in range(start+1, end):
        m = BARE_DIM.fullmatch(lines[i])
        if (m and len(lines[i].rstrip("\r\n")) + len(" As Variant") <= 1023 and not continued[i-1]
                and declarations[m[2].lower()] == 1 and m[2].lower() not in typed_refs):
            edits[i] = m[1] + m[2] + " As Variant" + m[3] + (m[4] or "")
    return edits


def _text(value):
    return " ".join("".join(c for c in unicodedata.normalize("NFKD", str(value).casefold())
                            if not unicodedata.combining(c)).strip(" .!").split())


def request(prompt):
    """Return (exact lower-case identifier, patch permission), never infer consent from 'sim'."""
    text = _text(prompt)
    m = re.fullmatch(
        rf"(?:(?:sim|confirmo)[, ]+)?(?:(?:pode|por favor)[, ]+)?"
        rf"(?:revise|revisar|analise|analisar|inspecione|inspecionar)"
        rf"(?P<fix> e (?:corrija|corrigir))? (?:a |o )?(?:(?:funcao|function|sub|rotina|procedimento) |(?=function[a-z0-9_]))"
        rf"(?:chamad[ao] )?(?P<quote>[\"\x27\x60]?)(?P<target>{ID})(?P=quote)"
        rf"(?P<after> e (?:corrija|corrigir)(?: se necessario)?)?"
        rf"(?:[, ]+sem executar(?: (?:a macro|macros|o sap))?)?", text, FLAGS)
    if (not m or m["target"] in {"indicada", "indicado", "anexa", "anexo", "vba", "sap", "sugerida"}
            or not re.search(rf"(?<!\w){re.escape(m['target'])}(?!\w)", str(prompt), FLAGS)):
        return None
    return m["target"], bool(m["fix"] or m["after"])


def resolve_confirmation(prompt, pending, source_id, digest):
    """Consume only a server-bound pending review from the same branch and source version."""
    if (not isinstance(pending, dict) or pending.get("kind") != OP or not source_id
            or pending.get("source_id") != source_id or pending.get("sha256") != digest
            or not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest)
            or not isinstance(pending.get("target"), str) or not re.fullmatch(ID, pending["target"], FLAGS)):
        return None
    mode = _text(prompt)
    if mode in {"sim", "confirmo", "pode", "pode revisar", "sim, pode revisar", "pode comecar por ela"}:
        return "Revise a função " + pending["target"]
    if mode in {"pode revisar e corrigir", "sim, pode revisar e corrigir"}:
        return "Revise e corrija a função " + pending["target"]
    return None


def _masked(line):
    if re.match(r"\s*Rem(?:\s|$)", line, FLAGS):
        return ""
    return TOKENS.sub(lambda m: '""' if m[0][0] == '"' else "", line).strip()


def inspect(sources, writable, target):
    """Return a redacted summary plus an internal module replacement, if justified."""
    if not isinstance(target, str) or not re.fullmatch(ID, target, FLAGS):
        raise GeneratedFileError("Nome de rotina VBA inválido.")
    matches = []
    for name, src in sources.items():
        lines = src.splitlines(keepends=True)
        code = [_masked(line.rstrip("\r\n")) for line in lines]
        for start, statement in enumerate(code):
            h = HEADER.match(statement)
            if not h or h[2].casefold() != target.casefold():
                continue
            end = next((i for i in range(start+1, len(lines)) if END.fullmatch(code[i]) or HEADER.match(code[i])), None)
            if end is None or not END.fullmatch(code[end]) or code[end].split()[-1].lower() != h[1].split()[0].lower():
                raise GeneratedFileError("Limites da rotina ambíguos. Nenhuma cópia criada.")
            matches.append((name, lines, code, start, end))
            if len(matches) > 1:
                raise GeneratedFileError("Nome de rotina ambíguo. Nenhuma cópia criada.")
    if not matches:
        raise GeneratedFileError("Rotina não encontrada pelo nome exato. Nenhuma cópia criada.")
    name, lines, code, start, end = matches[0]
    body = code[start+1:end]
    suppressed = any(re.search(r"\bOn\s+Error\s+Resume\s+Next\b", s, FLAGS) for s in body)
    message = f"Rotina localizada e lida sem executar VBA ou SAP ({sum(bool(s) for s in body)} linhas de código no corpo). "
    if suppressed:
        message += "Há supressão de erros (On Error Resume Next). "
    # No changes in conditional code, continued statements, classes or ambiguous procedure syntax.
    simple = (name in writable and not any(s.startswith("#") for s in code)
              and not any(s.endswith("_") or ":" in s for s in code[start:end+1])
              and not any(line.rstrip().endswith("_") for line in lines[max(0, start-1):end+1]))
    variants = _explicit_variants(lines, code, start, end) if name in writable else {}
    repeated = unused = 0
    if simple:
        # A leading, single, uninitialized scalar Dim has no side effects. Count even
        # comments and literals as possible uses; prefer missing a cleanup to deleting a live name.
        ascii_identifiers = all(s.isascii() for s in code[start:end+1])
        identifiers = Counter(word.casefold() for word in re.findall(ID, "".join(lines[start:end+1]), FLAGS))
        for i in range(start+1, end):
            if not code[i]:
                continue
            decl = re.fullmatch(rf"[ \t]*Dim[ \t]+({ID})[ \t]+As[ \t]+(?:String|Long|Integer|Boolean|Double|Single|Byte|Currency|Date)[ \t]*",
                                lines[i].rstrip("\r\n"), FLAGS)
            if not decl:
                break
            if identifiers[decl[1].casefold()] == 1 and ascii_identifiers:
                lines[i] = ""
                unused += 1
        for i in reversed(range(start+2, end)):
            # Two identical, adjacent error-mode settings, with no intervening executable statement.
            # Remove only the second entire physical line, never a comment, label, call or literal.
            if all(re.fullmatch(r"[ \t]*On[ \t]+Error[ \t]+Resume[ \t]+Next[ \t]*", lines[j].rstrip("\r\n"), FLAGS)
                   for j in (i-1, i)):
                lines[i] = ""
                repeated += 1
    if repeated:
        message += f" Diretivas repetidas de tratamento de erros a remover: {repeated}."
    if unused:
        message += f" Declarações locais sem uso a remover: {unused}."
    for i, replacement in variants.items():
        lines[i] = replacement
    if variants:
        message += f" Declarações locais de tipo implícito a explicitar com As Variant: {len(variants)}."
    changed = repeated + unused + len(variants)
    if not changed:
        message += "Não identifiquei correção automática segura no escopo suportado."
    return message, {name: "".join(lines)} if changed else {}, changed


def operation(digest, target, count):
    return [{"review": OP, "target": target.lower(), "source_sha256": digest, "changed_lines": count}]


def verified_summary(preview, applied_operations, receipt):
    """Render trusted native preview/receipt only after the editor verified the new workbook."""
    ops = preview["proposal"]
    if (len(ops) != 1 or ops != applied_operations or ops[0].get("review") != OP or receipt.get("validation") != "vba_roundtrip"
            or not re.fullmatch("[a-f0-9]{64}", str(receipt.get("output_sha256")))
            or receipt.get("output_sha256") == ops[0]["source_sha256"]
            or receipt.get("source_sha256") != ops[0]["source_sha256"]
            or receipt.get("changed_elements") != ops[0]["changed_lines"]):
        raise GeneratedFileError("Recibo de revisão incompatível.")
    descriptions = (
        ("Declarações locais de tipo implícito a explicitar com As Variant", "Declarações locais explicitadas como Variant"),
        ("Declarações locais sem uso a remover", "Declarações locais sem uso removidas"),
        ("Diretivas repetidas de tratamento de erros a remover", "Diretivas repetidas removidas"),
    )
    items = [(label, int(m[1])) for finding, label in descriptions
             if (m := re.search(re.escape(finding) + r": (\d+)\.", preview["summary"]))]
    if not items or sum(n for _, n in items) != receipt["changed_elements"]:
        raise GeneratedFileError("Contagem da revisão incompatível.")
    return "Cópia verificada sem executar macros. " + " ".join(f"{label}: {n}." for label, n in items)
