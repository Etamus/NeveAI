"""Static repair of simple local SAP GUI bindings in standard VBA modules."""

import re
import unicodedata

from neveai.utils.generated_files import GeneratedFileError

ACTION = "repair_sap_session"
_FLAGS = re.I | re.ASCII
_ID = r"[a-z][a-z0-9_]*"
_PROC = re.compile(rf"(?:(?:public|private|friend|static)\s+)*(sub|function|property\s+\w+)\s+({_ID})\b", _FLAGS)
_BIND = re.compile(
    rf'(?P<prefix>[ \t]*set\s+(?P<var>{_ID})\s*=\s*)'
    r'getobject\s*\(\s*"SAPGUI"\s*\)\s*\.\s*getscriptingengine'
    r'(?:\s*\.\s*children\s*\(\s*0\s*\)){2}', _FLAGS)
_TOKEN = re.compile(r'''"(?:[^"\r\n]|"")*"|'[^\r\n]*''')
_SAP = re.compile(r'\bgetscriptingengine\b|\bgetobject\s*\(\s*"SAPGUI"', _FLAGS)
_LIFECYCLE = re.compile(r"log[_ ]?(?:on|off|in|out)|sign[_ ]?(?:in|out)|"
                        r"(?:open|launch|start|close|connect|disconnect)_?sap|"
                        r"sap_?(?:open|launch|start|close|connect|disconnect)", _FLAGS)
_SENSITIVE = re.compile(r"RSYST-|/(?:nend|nex|i|o)(?:\d+)?\"|"
                        r"\.\s*(?:close\w*|opens?connection\w*|createsession|exec|run)\b", _FLAGS)


class SapRepairError(GeneratedFileError):
    """Safe, user-facing refusal from static SAP repair planning."""


def named_request(prompt):
    """Parse the target independently of workbook names, and consume the whole instruction."""
    text = unicodedata.normalize("NFKD", str(prompt).casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = " ".join(text.strip().rstrip(".!").split())
    verb = r"(?:corrij[ae]|corrigir|consert(?:e|ar)|ajust(?:e|ar)|repar(?:e|ar)|melhor(?:e|ar)|arrum(?:e|ar))"
    entity = r"(?:macro(?: vba)?|rotina|procedimento|sub)"
    target = rf"(?:{entity}\s+(?:(?:de|do|da|chamad[ao])\s+)?)(?P<name>{_ID})"
    # Only strip quotes around a single identifier, never around quoted instructions.
    text = re.sub(r"""["'`“‘]([a-z][a-z0-9_]*)["'`”’]""", r"\1", text)
    text = re.sub(r"^(?:(?:por favor|quero que(?: voce)?|preciso que(?: voce)?|pode|poderia)[ ,]+)+", "", text)
    text = re.sub(r"\s+e (?:me )?(?:devolva|retorne|entregue)(?: (?:o arquivo|a planilha|a copia))? corrigid[oa]$", "", text)
    sg = r"(?:conex(?:ao|oes)|sess(?:ao|oes)|vinculos?)"
    sap = r"(?:(?:com |ao |d[oa] |n[oa] |dela |dele )?(?:o )?sap(?: gui)?)"
    link = rf"(?:(?:as?|os?) )?(?:{sg} {sap}|{sap} {sg})"
    flow = r"(?:(?:o |seu |o seu )?(?:fluxo|percurso|caminho)(?: (?:da (?:macro|rotina)|de (?:execucao|conexao)|que (?:ela |ele )?(?:faz|segue)))?)"
    subject = rf"(?P<what>{link}(?: e {flow})?|{flow} e {link})"
    for pattern in (
        rf"{verb} (?:a |o )?{target}[,:;.]? (?:e )?(?:so |apenas )?{verb} {subject}",
        rf"{verb} {subject} (?:da|do|de|na|no) {target}",
        rf"{verb} {link} (?:da|do|de|na|no) {target} e (?P<what>{flow})",
        rf"(?:na|no|para a|para o) {target}[,:;]? (?:so |apenas )?{verb} {subject}",
        rf"{target}[:,] (?:so |apenas )?{verb} {subject}",
    ):
        m = re.fullmatch(pattern, text, _FLAGS)
        if m and len(m["name"]) <= 255 and m["name"] not in {"anexa", "anexo", "original", "vba", "anexada", "anexado"}:
            return m["name"], bool(re.search(r"\b(?:fluxo|percurso|caminho)\b", m["what"]))
    return None


def operation(digest, count, scope=None):
    item = {"repair": ACTION, "source_sha256": digest, "bindings": count}
    if scope:
        item.update(target=scope[0], workflow=scope[1])
    return [item]


def _lex(line):
    # Keep offsets for surgical RHS replacement; ignore quotes/remarks in intent detection.
    code = line.rstrip("\r\n")
    if re.match(r"\s*Rem(?:\s|$)", code, _FLAGS):
        return "", ""
    masked = list(code)
    for token in _TOKEN.finditer(code):
        if token[0].startswith("'"):
            code = code[:token.start()]
            break
        if token[0].lower() != '"sapgui"':
            masked[token.start():token.end()] = " " * len(token[0])
    return code, "".join(masked[:len(code)])


def _targets(source, writable, selected=None):
    lines = source.splitlines(keepends=True)
    lexed = [_lex(line) for line in lines]
    if not any(_SAP.search(mask) for _, mask in lexed):
        return []
    if any(mask.lstrip().startswith("#") for _, mask in lexed):
        raise SapRepairError("Projeto SAP com compilacao condicional: revise o vinculo manualmente.")
    found, start, proc = [], None, None
    for i, (code, mask) in enumerate(lexed):
        header = _PROC.match(mask.strip())
        if header:
            if proc:
                raise SapRepairError("Limites de rotina VBA ambiguos; revise o modulo SAP.")
            proc, start = header, i
        if _SAP.search(mask) and not proc:
            raise SapRepairError("Vinculo SAP fora de uma rotina reconhecida.")
        if not proc or not re.fullmatch(r"end\s+(?:sub|function|property)", code.strip(), _FLAGS):
            continue
        refs = [j for j in range(start + 1, i) if _SAP.search(lexed[j][1])]
        name = proc[2]
        proc = None
        if not refs or _LIFECYCLE.search(name) or (selected is not None and name.lower() not in selected):
            continue
        body = lexed[start + 1:i]
        hit = _BIND.fullmatch(lexed[refs[0]][0].rstrip())
        if not writable or not re.fullmatch(rf"(?:public\s+|private\s+)?sub\s+{name}\s*\(\s*\)", lexed[start][0].strip(), _FLAGS):
            raise SapRepairError("Reparo SAP exige uma Sub manual sem parametros em modulo padrao gravavel.")
        if name.lower().startswith("auto_") or any(
            _SENSITIVE.search(raw) or _LIFECYCLE.search(masked) for raw, masked in body
        ):
            raise SapRepairError("Vinculo SAP misturado a eventos ou ciclo de vida. Separe a rotina de trabalho do login e logoff.")
        if len(refs) != 1 or not hit:
            raise SapRepairError("Vinculo SAP indireto, repetido ou com indices nao suportados. Revise a atribuicao de sessao na rotina.")
        var = hit["var"]
        pre = [raw.strip() for raw, _ in lexed[start+1:refs[0]] if raw.strip()]
        if not all(re.fullmatch(rf"dim\s+{_ID}(?:\s+as\s+{_ID})?", line, _FLAGS) for line in pre) or not any(
            re.fullmatch(rf"dim\s+{var}(?:\s+as\s+(?:object|variant))?", line, _FLAGS) for line in pre
        ):
            raise SapRepairError("O vinculo SAP deve inicializar uma variavel local antes de comandos, condicionais ou tratamento de erros.")
        if any(re.search(rf"\b{var}\b(?!\s*\.\s*(?:findbyid|info|busy|id)\b)", masked, _FLAGS)
               for _, masked in lexed[refs[0]+1:i]):
            raise SapRepairError("Uso indireto ou reatribuicao da sessao SAP; revise a rotina antes de editar.")
        found.append((refs[0], hit.end("prefix"), hit.end()))
    if proc:
        raise SapRepairError("Rotina VBA incompleta; revise o modulo SAP.")
    return found


_CALL = re.compile(rf"(?:Call\s+)?({_ID})(?:\(\s*\))?", _FLAGS)
_WAIT = re.compile(r'application\.wait\s*\(now\s*\+\s*timevalue\("0{1,2}:00:\d\d"\)\)', _FLAGS)


def _scoped(sources, target, flow):
    """Resolve an identifier or a whole CamelCase word, not an arbitrary substring."""
    procs = {}
    for module, source in sources.items():
        current = None
        for i, line in enumerate(source.splitlines()):
            raw, masked = _lex(line)
            header = _PROC.match(masked.strip())
            if header:
                current = (header[2], [])
            elif current and re.fullmatch(r"end\s+(?:sub|function|property)", masked.strip(), _FLAGS):
                name, body = current
                procs[module, name] = body
                current = None
            elif current and raw.strip():
                current[1].append((i, raw.strip()))

    def words(name):
        return re.findall(r"[A-Z]+(?=[A-Z][a-z]|[^a-zA-Z]|$)|[A-Z]?[a-z]+|\d+", name)

    chosen = {k for k in procs if k[1].lower() == target}
    if not chosen:
        chosen = {k for k in procs if target in (w.lower() for w in words(k[1]))}
    modules = {k[0] for k in chosen}
    if len(modules) != 1:
        raise SapRepairError(f"Qual é o nome exato da rotina VBA? Não identifiquei uma única rotina para {target}.")
    module = modules.pop()
    defs = {k[1].lower(): k for k in procs if k[0] == module}
    direct = re.compile(rf"(?:Call\s+)?(?:({_ID})\s*\.\s*)?({_ID})(?:\(\s*\))?", _FLAGS)
    calls = {k: {defs[m[2].lower()] for _, line in body if (m := direct.fullmatch(line))
                 and (not m[1] or m[1].casefold() == module.casefold()) and m[2].lower() in defs}
             for k, body in procs.items()}
    if len(chosen) > 1:
        reached = {next(iter(chosen))}
        while True:
            more = {k for k in chosen if calls[k] & reached or any(k in calls[p] for p in reached)}
            if more <= reached:
                break
            reached |= more
        if reached != chosen:
            raise SapRepairError(f"Há rotinas diferentes com o nome {target}. Indique a Sub exata.")
    selected = set(chosen)
    for k in chosen:
        selected.update(p for p in calls[k] if not _LIFECYCLE.search(p[1]) and
                        any(_BIND.fullmatch(_lex(line)[0]) for _, line in procs[p]) and
                        # A named entry point must not silently change a worker shared with other flows.
                        not any(p in edges for caller, edges in calls.items() if caller not in chosen))
    remove = set()
    if flow:
        # Accept only a straight-line open / [wait] / login / worker / logoff block.
        # The transaction, backup and shared lifecycle procedures stay byte-for-byte intact.
        workers = {k for k in selected if any(_BIND.fullmatch(line) for _, line in procs[k])}
        if any(edges & workers for caller, edges in calls.items() if caller not in selected):
            raise SapRepairError("A rotina de trabalho é compartilhada. Indique a Sub que deve usar a nova sessão.")
        for k in chosen:
            body = procs[k]
            for j, (_, line) in enumerate(body):
                call = _CALL.fullmatch(line)
                if not call or defs.get(call[1].lower()) not in workers:
                    continue
                before = j - 2
                if before >= 0 and _WAIT.fullmatch(body[before][1]):
                    before -= 1
                if before < 0 or j+1 >= len(body):
                    continue
                indices = [before, j-1, j+1]
                names = [_CALL.fullmatch(body[n][1]) for n in indices]
                roles = [r"(?:open|start|launch)_?sap$", r"log(?:on|in)_?sap$", r"log(?:off|out)_?sap$"]
                if (all(m and m[1].lower() in defs and re.search(pattern, m[1], _FLAGS)
                        for m, pattern in zip(names, roles)) and before == 0 and
                    not any(re.match(r"(?:on error|resume|go\s*to)\b|\w+:|#", stmt, _FLAGS) for _, stmt in body) and
                    not any(_LIFECYCLE.search(stmt) for _, stmt in body[j+2:])):
                    remove.update(body[n][0] for n in [*range(before, j), j+1])
        if not remove:
            raise SapRepairError("Qual etapa do percurso SAP deve mudar? Não encontrei uma sequência isolada de abertura, trabalho e saída.")
    return module, {p[1].lower() for p in selected}, remove


def repairs(sources, writable, target="", flow=False):
    reserved = {s.casefold() for s in sources}
    # Reserve every use, not just procedure declarations (locals can shadow functions).
    lifecycle = False
    for source in sources.values():
        reserved.update(re.findall(r"\bneveconfirmedsession\d*\b", source.lower()))
        lifecycle |= any(_LIFECYCLE.search(m[2]) for line in source.splitlines()
                         if (m := _PROC.match(line.strip())))
    guard = ("    If engine.Connections.Count <> 1 Or candidate.Parent.Sessions.Count <> 1 Then GoTo Ambiguous\n"
             if lifecycle else "")
    changed, count, suffix = {}, 0, 0
    scope = _scoped(sources, target, flow) if target else None
    for module, source in sources.items():
        if scope and module != scope[0]:
            continue
        targets = _targets(source, module in writable, scope[1] if scope else None)
        if not targets:
            continue
        while True:
            helper = "NeveConfirmedSession" + (str(suffix) if suffix else "")
            suffix += 1
            if helper.lower() not in reserved:
                break
        lines = source.splitlines(keepends=True)
        for row, start, end in targets:
            lines[row] = lines[row][:start] + helper + "()" + lines[row][end:]
        if scope:
            for row in scope[2]:
                lines[row] = ""
        newline = "\r\n" if "\r\n" in source else "\n"
        template = _HELPER.replace("NeveConfirmedSession", helper).replace("{guard}", guard)
        changed[module] = "".join(lines) + template.replace("\n", newline)
        count += len(targets)
    if not changed:
        raise SapRepairError("Nenhum vinculo direto SAP de trabalho foi encontrado. Abertura, login e logoff nao sao alterados.")
    return changed, count


_HELPER = '''
Private Function NeveConfirmedSession() As Object
    Dim engine As Object, candidate As Object, info As Object
    Dim sid As String, client As String, account As String
    On Error GoTo Unavailable
    Set engine = VBA.Interaction.GetObject("SAPGUI").GetScriptingEngine
    Set candidate = engine.ActiveSession
    If candidate Is Nothing Then GoTo Unavailable
    If candidate.Busy Then GoTo Unavailable
{guard}    Set info = candidate.Info
    sid = Trim$(info.SystemName)
    client = Trim$(info.Client)
    account = Trim$(info.User)
    If sid = "" Or client = "" Or account = "" Then GoTo Unavailable
    If VBA.Interaction.MsgBox("Usar a sessao SAP ativa?" & vbCrLf & "Sistema: " & sid & _
        vbCrLf & "Mandante: " & client & vbCrLf & "Usuario: " & account & _
        vbCrLf & "Sessao: " & candidate.Id, vbYesNo Or vbDefaultButton2, "Confirmar sessao SAP") <> vbYes Then
        On Error GoTo 0
        Err.Raise vbObjectError + 701, , "Operacao cancelada; sessao SAP nao autorizada."
    End If
    If candidate.Busy Then GoTo Unavailable
    If candidate.Info.SystemName <> sid Or candidate.Info.Client <> client Or candidate.Info.User <> account Then GoTo Unavailable
{guard}    Set NeveConfirmedSession = candidate
    Exit Function
Ambiguous:
    On Error GoTo 0
    Err.Raise vbObjectError + 703, , "Login/logoff legado presente. Nao prossiga com varias conexoes ou sessoes SAP."
Unavailable:
    On Error GoTo 0
    Err.Raise vbObjectError + 702, , "Ative uma sessao SAP autenticada e livre, com scripting autorizado."
End Function
'''
