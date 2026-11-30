"""Real, disposable chat smoke. Run with the backend Python after restarting NeveAI."""
import argparse
import hashlib
import io
import re
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymupdf
import requests
import socketio
from docx import Document
from openpyxl import load_workbook


BASE = "http://127.0.0.1:8080"
LOG = Path(__file__).resolve().parents[1] / "logs" / "backend.log"


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def visible_reply(reply):
    text = re.sub(r"<think\b[^>]*>.*?</think>|<details\b[^>]*>.*?</details>", " ",
                  reply.get("content") or "", flags=re.I | re.S)
    return " ".join(unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold().split())


def check_scope_clarification(reply):
    text = visible_reply(reply)
    check(not reply.get("files"), "An underspecified macro rewrite produced a file")
    check(text and re.search(r"macro|rotina|codigo|processo|planilha|vba|melhor|alter|objetivo|resultado|priori|aspecto", text)
          and ("?" in text or re.search(r"especifi|detalh|inform|descrev|escolh|indic|conte|diga|explique|preciso saber", text)),
          "Expected an invitation to clarify the requested change, got: " + text[:250])


class Smoke:
    def __init__(self):
        self.http = requests.Session()
        self.socket = socketio.Client(reconnection=False)
        self.socket.on("events", self.receive)
        self.chats, self.files, self.tasks, self.originals = {}, set(), set(), {}
        self.model = None

    def api(self, method, path, **kwargs):
        r = self.http.request(method, BASE + path, timeout=240, **kwargs)
        r.raise_for_status()
        return r

    def connect(self, requested):
        token = self.api("GET", "/api/v1/auths/").json()["token"]
        self.http.headers["Authorization"] = "Bearer " + token
        self.idle()
        local = self.api("GET", "/llamacpp/models").json()["models"]
        loaded = [m["id"] for m in local if m["is_loaded"]]
        if len(loaded) == 1:
            check(requested in (None, loaded[0]), f"Already loaded: {loaded[0]}; refusing to switch")
            self.model = loaded[0]
        elif loaded:
            check(requested in loaded, f"Choose one already loaded with --model: {loaded}")
            self.model = requested
        else:
            check(requested, "No local model loaded. Supply --model ID for a serving model, "
                  "or load your usual model manually before running.")
            check(requested not in {m["id"] for m in local}, f"{requested} is not loaded; load it manually first")
            self.model = requested
        models = self.api("GET", "/api/models").json()["data"]
        check(any(m["id"] == self.model for m in models), f"Model not advertised: {self.model}")
        self.socket.connect(BASE, socketio_path="ws/socket.io", auth={"token": token}, transports=["websocket"])
        print(f"Chat model: {self.model}", flush=True)

    def idle(self):
        deadline = time.monotonic() + 5
        while active := set(self.api("GET", "/api/tasks").json()["tasks"]):
            check(active <= self.tasks and time.monotonic() < deadline, "Generation active; refusing to start a turn")
            time.sleep(0.2)

    def remember(self, files):
        for item in files:
            if item.get("generated") is True:
                self.files.add(item["id"])

    def receive(self, packet):
        state = self.chats.get(packet.get("chat_id"))
        if state is None or packet.get("message_id") not in (None, state["answer"]):
            return
        event = packet.get("data") or {}
        kind, data = event.get("type"), event.get("data") or {}
        if kind == "chat:message:files":
            self.remember(data.get("files", []))
        if kind == "chat:message:error":
            state["error"] = str(data)
        if kind == "chat:message:error" or (kind == "chat:completion" and data.get("done")):
            state["done"].set()

    def content(self, fid):
        return self.api("GET", f"/api/v1/files/{fid}/content").content

    def upload(self, name, data, mime, *, process=False):
        params = {"process": "true", "process_in_background": "false"} if process else {"process": "false"}
        f = self.api("POST", "/api/v1/files/", params=params,
                     files={"file": (name, data, mime)}).json()
        self.files.add(f["id"])
        return {"type": "file", "id": f["id"], "name": name, "content_type": mime, "meta": f["meta"]}

    def answer(self, chat):
        state = self.chats[chat]
        msg = self.api("GET", "/api/v1/chats/" + chat).json()["chat"]["history"]["messages"][state["answer"]]
        self.remember(msg.get("files") or [])
        return msg

    def turn(self, label, prompt, source=None, *, expect_file=True):
        self.idle()
        uid, aid = uuid4().hex, uuid4().hex
        attachments = [source] if source else []
        msg = {"role": "user", "content": prompt, "files": attachments}
        parent = dict(msg, id=uid, parentId=None, childrenIds=[aid], done=True)
        answer = dict(id=aid, parentId=uid, childrenIds=[], role="assistant", content="", done=False, model=self.model)
        chat = self.api("POST", "/api/v1/chats/new", json={"chat": {
            "title": f"Disposable engine QA: {label} {uid[:8]}", "models": [self.model], "params": {},
            "history": {"currentId": aid, "messages": {uid: parent, aid: answer}}, "messages": [parent, answer],
        }}).json()["id"]
        state = self.chats[chat] = {"answer": aid, "done": threading.Event(), "error": None}
        response = self.api("POST", "/api/chat/completions", json={
            "model": self.model, "messages": [msg], "files": attachments, "features": {"file_generation": True},
            "chat_id": chat, "id": aid, "parent_id": uid, "parent_message": parent, "stream": True,
            "session_id": self.socket.get_sid(), "params": {"reasoning_mode": "quick", "no_think": True, "max_tokens": 2048},
            "background_tasks": dict(title_generation=False, tags_generation=False, follow_up_generation=False),
        }).json()
        task = response.get("task_id")
        if task:
            self.tasks.add(task)
        check(state["done"].wait(360), f"{label}: no completion within 360s")
        deadline = time.monotonic() + (4 if expect_file else 0)
        while True:
            answer = self.answer(chat)
            check(not state["error"] and not answer.get("error"), f"{label}: {state['error'] or answer.get('error')}")
            items = answer.get("files") or []
            if items or time.monotonic() >= deadline:
                break
            time.sleep(0.2)
        return answer

    def generate(self, label, prompt, ext, source=None, *, expected_reply=None):
        answer = self.turn(label, prompt, source)
        if expected_reply is not None:
            check(answer.get("content") == expected_reply, f"{label}: unexpected reply: {answer.get('content')!r}")
        items = answer.get("files") or []
        check(len(items) == 1, f"{label}: expected one file, got {len(items)}. {answer.get('content', '')[:300]}")
        f = items[0]
        check(f.get("generated") is True and Path(f["name"]).suffix.lower() == "." + ext, f"{label}: wrong deliverable")
        check(not source or source["id"] != f["id"], f"{label}: output reused the source ID")
        return f, self.content(f["id"])

    def edit(self, label, prompt, ext, source, before, validation=None, *, expected_reply=None):
        self.originals[source["id"]] = before
        check(self.content(source["id"]) == before, f"{label}: unexpected input bytes")
        f, after = self.generate(label, prompt, ext, source, expected_reply=expected_reply)
        report = f["meta"]["data"]["document_edit"]
        check(report["source_file_id"] == source["id"] and report["source_sha256"] == digest(before)
              and report["output_sha256"] == digest(after) and after != before,
              f"{label}: invalid edit receipt or no change")
        check(not validation or report["validation"] == validation, f"{label}: wrong edit engine: {report}")
        check(self.content(source["id"]) == before, f"{label}: source overwritten")
        return after

    def cleanup(self):
        errors = []

        def attempt(label, fn):
            try:
                fn()
            except Exception as exc:
                errors.append(f"{label}: {exc}")

        # Only operate on IDs returned for this run. Recover file cards even after a failed assertion.
        if self.chats:
            def stop_pending():
                # A timed-out submission may already have started a task on the server.
                for chat in self.chats:
                    self.tasks.update(self.api("GET", "/api/tasks/chat/" + chat).json()["task_ids"])
                active = self.api("GET", "/api/tasks").json()["tasks"]
                for task in self.tasks.intersection(active):
                    self.api("POST", "/api/tasks/stop/" + task)
            attempt("stop own tasks", stop_pending)
        for chat in self.chats:
            attempt(chat, lambda: self.answer(chat))
        for fid, before in self.originals.items():
            attempt(fid, lambda: check(self.content(fid) == before, "original not preserved"))
        if self.socket.connected:
            attempt("disconnect", self.socket.disconnect)
        for path in [*("/api/v1/chats/" + c for c in self.chats), *("/api/v1/files/" + f for f in self.files)]:
            attempt(path, lambda: self.api("DELETE", path))
        self.http.close()
        return errors


def pdf_text(data):
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        check("typst" in str(doc.metadata).lower(), "PDF is not a Typst report")
        return " ".join(" ".join(p.get_text() for p in doc).split())


def pdf(s):
    old, new, keep = "Lote Coral", "Lote Jade", "Reserva Lunar"
    f, before = s.generate("pdf-create", f'Crie um relatorio PDF com o titulo "Inventario". '
                           f'Inclua dois paragrafos com os textos exatos "{old}" e "{keep}".', "pdf")
    text = pdf_text(before)
    check(text.count(old) == 1 and keep in text and new not in text, "PDF fixture text mismatch")
    after = s.edit("pdf-revise", f'Substitua "{old}" por "{new}".',
                   "pdf", f, before, "report_source_patch")
    check(pdf_text(after) == text.replace(old, new), "PDF revision changed unrelated text")


def sheet(data):
    book = load_workbook(io.BytesIO(data), read_only=True)
    try:
        return {s.title: list(s.values) for s in book}
    finally:
        book.close()


def spreadsheet(s, log, standard=False):
    rows = [("Produto", "Quantidade"), ("Arroz", 2), ("Milho", 5)]
    def offset():
        return log.stat().st_size if log.is_file() else 0

    def marker(start, expected):
        if log.is_file():
            with log.open("rb") as stream:
                stream.seek(start)
                return any(expected in line for line in stream)
        return False

    start = offset()
    prompt = ("Crie uma planilha XLSX com uma unica aba Estoque. Use exatamente "
              "A1 Produto, B1 Quantidade, A2 Arroz, B2 2, A3 Milho, B3 5. Use numeros nas quantidades." if standard
              else "Crie uma planilha com a aba Estoque, os cabeçalhos Produto e Quantidade e duas linhas: Arroz e 2, Milho e 5.")
    f, before = s.generate("xlsx-create", prompt, "xlsx")
    contents = sheet(before)
    check(contents == {"Estoque": rows}, f"Unexpected XLSX data, sheet name or numeric types: {contents!r}")
    created = marker(start, b"Spreadsheet-RL: accepted creation plan")
    start = offset()
    after = s.edit("xlsx-cell", "Altere B2 para 7", "xlsx", f, before)
    rows[1] = ("Arroz", 7)
    check(sheet(after) == {"Estoque": rows}, "XLSX cell edit changed unrelated data")
    edited = marker(start, b"Spreadsheet-RL: accepted cell proposal")
    if standard:
        check(not created and not edited, "Expected the standard XLSX path, but the specialist was active")
        return
    check(created and edited, f"XLSX artifacts OK; Spreadsheet-RL unconfirmed (create={created}, edit={edited}). "
          f"Check backend pilot mode, weights and INFO log: {log}")


def docx(s):
    d = Document()
    d.add_paragraph("Status inicial.")
    d.add_paragraph("Detalhe preservado.")
    buf = io.BytesIO()
    d.save(buf)
    before = buf.getvalue()
    f = s.upload("qa-word.docx", before, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    after = s.edit("docx-tracked", 'Substitua "inicial" por "final" com controle de alteracoes.',
                   "docx", f, before, "verified_word_revision")
    with ZipFile(io.BytesIO(after)) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    for path, expected in [(".//w:del//w:delText", ["inicial"]), (".//w:ins//w:t", ["final"])]:
        check([n.text for n in root.findall(path, ns)] == expected, f"Invalid DOCX revision: {path}")
    check("Detalhe preservado." in [n.text for n in root.findall(".//w:t", ns)], "Lost unrelated paragraph")


def macro(s):
    from pyopenvba import ExcelFile
    from pyopenvba.vba import split_attribute_header

    with tempfile.TemporaryDirectory(prefix="neve-smoke-") as tmp:
        path = Path(tmp) / "qa.xlsm"
        with ExcelFile.create_new(path):
            pass
        with ExcelFile(path) as book:
            original = dict(book.vba_modules())
        before = path.read_bytes()
        f = s.upload(path.name, before, "application/vnd.ms-excel.sheet.macroEnabled.12")
        after = s.edit("xlsm-manual", 'Adicione uma macro VBA manual ao XLSM anexo. Crie o modulo AvisosQA '
                       'com uma unica Sub Saudacao() contendo somente MsgBox "Ola QA".',
                       "xlsm", f, before, "vba_roundtrip")
        with ZipFile(io.BytesIO(before)) as a, ZipFile(io.BytesIO(after)) as b:
            check(set(a.namelist()) == set(b.namelist()) and
                  [n for n in a.namelist() if a.read(n) != b.read(n)] == ["xl/vbaProject.bin"],
                  "Changed workbook parts outside VBA project")
        output = path.with_name("result.xlsm")
        output.write_bytes(after)
        with ExcelFile(output) as book:
            modules = dict(book.vba_modules())
        _, body = split_attribute_header(modules.pop("AvisosQA"))
        lines = [line.strip() for line in body.splitlines() if line.strip() and not line.lstrip().startswith("'")]
        if lines and lines[0].lower() == "option explicit":
            lines.pop(0)
        check(modules == original and len(lines) == 3 and re.fullmatch(r"(?:Public +)?Sub +Saudacao\(\)", lines[0], re.I)
              and re.fullmatch(r'(?i:MsgBox) +"Ola QA"', lines[1]) and lines[2].lower() == "end sub",
              "Expected only the requested manual MsgBox routine; VBA was not executed")


def sap_workbook(s, path):
    before = path.read_bytes()
    f = s.upload("session-qa.xlsb", before, "application/vnd.ms-excel.sheet.binary.macroEnabled.12")
    after = s.edit("sap-session", "Quero que corrija a conexão SAP da macro e me devolva corrigido",
                   "xlsb", f, before, "vba_roundtrip",
                   expected_reply="Copia criada e verificada sem executar macros. Revise as rotinas antes de usar")
    with ZipFile(io.BytesIO(before)) as source, ZipFile(io.BytesIO(after)) as result:
        check(set(source.namelist()) == set(result.namelist()) and
              [n for n in source.namelist() if source.read(n) != result.read(n)] == ["xl/vbaProject.bin"],
              "Unexpected changes outside the VBA project")


def macro_scope(s, path):
    before = path.read_bytes()
    f = s.upload("estoque-qa.xlsb", before, "application/vnd.ms-excel.sheet.binary.macroEnabled.12")
    s.originals[f["id"]] = before
    reply = s.turn("macro-scope", "Melhore a macro por completo", f)
    check_scope_clarification(reply)
    check(s.content(f["id"]) == before, "Clarification modified the upload")
    print((reply.get("content") or "")[:480], flush=True)


def macro_report(s):
    from pyopenvba import ExcelFile
    with tempfile.TemporaryDirectory(prefix="neve-macro-report-") as tmp:
        path = Path(tmp) / "estoque.xlsm"
        with ExcelFile.create_new(path):
            pass
        book = load_workbook(path, keep_vba=True)
        try:
            book.active.append(["Produto", "Quantidade"])
            book.active.append(["Jaspe", 37])
            book.save(path)
        finally:
            book.vba_archive.close()
            book.close()
        before = path.read_bytes()
    f = s.upload(path.name, before, "application/vnd.ms-excel.sheet.macroEnabled.12")
    s.originals[f["id"]] = before
    _, after = s.generate("macro-report", "Leia a planilha anexa e prepare um resumo em PDF. Informe o produto e a quantidade.", "pdf", f)
    with pymupdf.open(stream=after, filetype="pdf") as doc:
        text = " ".join(page.get_text() for page in doc).casefold()
        check("jaspe" in text and "37" in text, "PDF did not contain the input values")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="Serving model ID; never loads, unloads or changes the selected chat model")
    parser.add_argument("--backend-log", type=Path, default=LOG, help="Live INFO log for Spreadsheet-RL acceptance markers")
    parser.add_argument("--standard-xlsx", action="store_true", help="Test the standard XLSX path instead of the opt-in pilot")
    parser.add_argument("--sap-only", type=Path, help="Test SAP session repair on a disposable upload of this XLSB; never runs VBA")
    parser.add_argument("--macro-scope-only", type=Path, help="Test that an unspecified VBA improvement asks for scope rather than creating a report")
    args = parser.parse_args()
    smoke, failures = Smoke(), []
    try:
        smoke.connect(args.model)
        cases = ([("Macro scope", lambda s: macro_scope(s, args.macro_scope_only)), ("XLSM to PDF", macro_report)] if args.macro_scope_only else
                 [("SAP XLSB", lambda s: sap_workbook(s, args.sap_only))] if args.sap_only else
                 [("PDF", pdf), ("XLSX", lambda s: spreadsheet(s, args.backend_log, args.standard_xlsx)),
                  ("DOCX", docx), ("XLSM", macro)])
        for name, run in cases:
            try:
                run(smoke)
                print(f"PASS {name}", flush=True)
            except Exception as exc:
                failures.append(f"{name}: {type(exc).__name__}: {exc}")
                print("FAIL " + failures[-1], file=sys.stderr, flush=True)
    except Exception as exc:
        failures.append(f"Preflight: {exc}")
        print(failures[-1], file=sys.stderr)
    finally:
        for error in smoke.cleanup():
            failures.append(error)
            print("CLEANUP FAIL " + error, file=sys.stderr)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
