"""Disposable current and saved-legacy XLSB conversations; never executes VBA."""
import argparse
import re
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from pyopenvba import ExcelFile

if __package__:
    from .test_tools_engines_live import Smoke, check, check_scope_clarification, digest
else:
    from test_tools_engines_live import Smoke, check, check_scope_clarification, digest


ROOT = Path(__file__).resolve().parents[1]
FIRST = "Melhore a macro por completo"
SECOND = "Melhore a macro de USE, s\u00f3 corrija as conex\u00f5es dela SAP e o caminho que ela faz"
MIME = "application/vnd.ms-excel.sheet.binary.macroEnabled.12"
OLD_QUESTION = (
    "Nenhum arquivo foi alterado. Para devolver uma c\u00f3pia editada em XLSB, qual rotina da macro deve mudar "
    'e qual resultado voc\u00ea espera? Por exemplo: na macro, troque "Texto atual" por "Texto novo" em uma mensagem. '
    "Uma melhoria geral n\u00e3o define uma edi\u00e7\u00e3o verific\u00e1vel. Se deseja um relat\u00f3rio separado, indique o formato."
)
OLD_REFUSAL = ("Nao foi possivel preparar o arquivo: Somente o vinculo da sessao ativa da macro revisada e suportado. "
               "Nao e possivel diagnosticar login, credenciais, transacoes ou permissoes por esta rota.")


def seed_legacy(s, f, extended):
    texts = [FIRST, OLD_QUESTION, SECOND, OLD_REFUSAL]
    if extended:
        texts += ["N\u00e3o entendi", OLD_QUESTION, "Corrija a conex\u00e3o SAP", OLD_REFUSAL]
    ids = [uuid4().hex for _ in texts]
    nodes = [dict(id=uid, role="assistant" if i % 2 else "user", content=texts[i], done=True,
                  parentId=ids[i-1] if i else None, childrenIds=ids[i+1:i+2])
             for i, uid in enumerate(ids)]
    nodes[0]["files"] = [f]
    chat = s.api("POST", "/api/v1/chats/new", json={"chat": {
        "title": "Disposable legacy USE retry", "models": [s.model], "params": {}, "messages": nodes,
        "history": {"currentId": ids[-1], "messages": dict(zip(ids, nodes))},
    }}).json()["id"]
    s.chats[chat] = {"answer": ids[-1], "done": threading.Event(), "error": None}
    return chat


def folded(text):
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()


def follow_up(s, chat, prompt=SECOND, *, branch_at=None, root_prompt=FIRST):
    s.idle()
    path = "/api/v1/chats/" + chat
    history = s.api("GET", path).json()["chat"]["history"]
    messages = history["messages"]
    check(history["currentId"] == s.chats[chat]["answer"], "Unexpected current conversation tip")
    a1 = messages[branch_at or history["currentId"]]
    check(a1["role"] == "assistant", "Expected an assistant branch point")
    branch = [a1]
    while branch[-1]["parentId"]:
        branch.append(messages[branch[-1]["parentId"]])
    branch.reverse()
    check(branch[0]["content"] == root_prompt, "Wrong source turn")
    uid, aid = uuid4().hex, uuid4().hex
    u2 = dict(id=uid, parentId=a1["id"], childrenIds=[aid], role="user", content=prompt, done=True)
    a2 = dict(id=aid, parentId=uid, childrenIds=[], role="assistant", content="", done=False, model=s.model)
    a1["childrenIds"].append(uid)
    messages.update({uid: u2, aid: a2})
    history["currentId"] = aid
    # Like Chat.svelte, save the branch before completion. No attachment on either new node.
    s.api("POST", path, json={"chat": {"history": history, "messages": [*branch, u2, a2]}})
    state = s.chats[chat] = {"answer": aid, "done": threading.Event(), "error": None}
    task = s.api("POST", "/api/chat/completions", json={
        "model": s.model, "messages": [{"role": m["role"], "content": m["content"]} for m in [*branch, u2]],
        "features": {"file_generation": True}, "chat_id": chat, "id": aid, "parent_id": uid,
        "parent_message": u2, "stream": True, "session_id": s.socket.get_sid(),
        "background_tasks": dict(title_generation=False, tags_generation=False, follow_up_generation=False),
        "params": {"reasoning_mode": "quick", "no_think": True, "max_tokens": 2048},
    }).json().get("task_id")
    if task:
        s.tasks.add(task)
    check(state["done"].wait(360), f"No completion for: {prompt[:80]}")
    deadline = time.monotonic() + 4
    while True:
        answer = s.answer(chat)
        check(not state["error"] and not answer.get("error"), f"Follow-up returned an error: {state['error'] or answer.get('error')}")
        if answer.get("files") or time.monotonic() >= deadline:
            return answer
        time.sleep(0.2)


def verify_copy(original, result):
    with ZipFile(original) as a, ZipFile(result) as b:
        names = set(a.namelist())
        check(len(a.namelist()) == len(b.namelist()) == len(names) and set(b.namelist()) == names,
              "Package members added, duplicated or removed")
        check("xl/workbook.bin" in names and {n for n in names if a.read(n) != b.read(n)} == {"xl/vbaProject.bin"},
              "Expected a binary workbook with only its VBA project changed")
    with ExcelFile(original) as a, ExcelFile(result) as b:
        old, new = a.vba_modules(), b.vba_modules()
    module = "trocaUseSub"
    check(old.keys() == new.keys() and {n for n in old if old[n] != new[n]} == {module},
          "Unexpected set of changed VBA modules")
    expected = old[module]
    for proc in ("buttonSubsUSE", "changeStockUSE"):
        match = re.search(rf"(?ims)^Sub {proc}\(\)\r?\n.*?^End Sub\b", expected)
        check(match, f"Fixture missing {proc}")
        body = match[0]
        if proc == "buttonSubsUSE":
            check(body.index("Call changeStockUSE") < body.index("Call functionDailyBackup"), "Unexpected USE button")
            for line in ("Call functionOpenSAP", 'application.Wait (Now + TimeValue("0:00:07"))',
                         "Call functionLogonSAP", "Call functionLogoffSAP"):
                body, n = re.subn(r"(?im)^[ \t]*" + re.escape(line) + r"[ \t]*\r?\n", "", body)
                check(n == 1, "Fixture no longer has expected lifecycle sequence")
        else:
            bind = 'Set session = GetObject("SAPGUI").GetScriptingEngine.Children(0).Children(0)'
            check(body.count(bind) == 1, "Unexpected original session binding")
            body = body.replace(bind, "Set session = NeveConfirmedSession()")
        expected = expected[:match.start()] + body + expected[match.end():]
    # This checks every other call, transaction, screen ID, backup path and unrelated procedure.
    check(new[module].startswith(expected), "Existing VBA changed beyond the USE binding and button lifecycle")
    helper = new[module][len(expected):].strip()
    check(re.fullmatch(r"(?is)Private Function NeveConfirmedSession\(\) As Object\b.*?End Function", helper)
          and len(re.findall(r"(?im)^End Function\b", helper)) == 1, "Unexpected appended VBA")
    for marker in ("engine.ActiveSession", "candidate.Busy", "info.SystemName", "info.Client", "info.User",
                   "MsgBox(", "<> vbYes Then", "Err.Raise", "Set NeveConfirmedSession = candidate"):
        check(marker in helper, "Missing confirmed-session guard: " + marker)
    check(not re.search(r"(?i)\b(?:functionOpenSAP|functionLogonSAP|functionLogoffSAP|Shell|CreateObject|"
                        r"OpenConnection|findById|sendVKey|SaveAs)\b", helper), "Helper introduced unrelated actions")


def verify_sap_answer(s, answer, f, before, original, result):
    files = answer.get("files") or []
    check(len(files) == 1 and files[0].get("generated") is True, "Expected one generated SAP repair")
    card = files[0]
    check(card["id"] != f["id"] and Path(card["name"]).suffix.lower() == ".xlsb", "Not a new XLSB")
    after = s.content(card["id"])
    report = card["meta"]["data"]["document_edit"]
    check(report["source_file_id"] == f["id"] and report["source_sha256"] == digest(before)
          and report["output_sha256"] == digest(after) and report["validation"] == "vba_roundtrip",
          "Receipt does not bind the generated file to the first-turn upload")
    result.write_bytes(after)
    verify_copy(original, result)
    check(s.content(f["id"]) == before, "Original upload was overwritten")


def run(s, scenario="current"):
    matches = list((ROOT / "backend/data/uploads").glob("6880183e*.xlsb"))
    check(len(matches) == 1, "Expected exactly one matching XLSB fixture")
    fixture = matches[0]
    before = fixture.read_bytes()
    with tempfile.TemporaryDirectory(prefix="neve-use-") as temp:
        original, result = (Path(temp) / name for name in ("source.xlsb", "output.xlsb"))
        original.write_bytes(before)
        f = s.upload(fixture.name.split("_", 1)[-1], original.read_bytes(), MIME)
        s.originals[f["id"]] = before
        try:
            if scenario == "current":
                existing = set(s.chats)
                reply = s.turn("USE scope", FIRST, f)
                check_scope_clarification(reply)
                chat, = set(s.chats) - existing
            else:
                chat = seed_legacy(s, f, scenario == "legacy-tip")
            check(s.content(f["id"]) == before, "Source changed before retry")
            answer = follow_up(s, chat)
            text = answer.get("content") or ""
            print(scenario + ":", text[:400], flush=True)
            check("copia" in folded(text) and "sem executar" in folded(text), "Missing static-copy confirmation")
            verify_sap_answer(s, answer, f, before, original, result)
        finally:
            check(fixture.read_bytes() == before, "On-disk fixture was not preserved")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Already serving model ID; never switches or loads a model")
    args = parser.parse_args()
    smoke = Smoke()
    try:
        smoke.connect(args.model)
        for scenario in ("current", "legacy-refusal", "legacy-tip"):
            run(smoke, scenario)
    finally:
        errors = smoke.cleanup()
        check(not errors, "Cleanup failed: " + "; ".join(errors))
    print("PASS: persisted first-turn attachment, USE-only VBA and unchanged workbook contents.")


if __name__ == "__main__":
    main()
