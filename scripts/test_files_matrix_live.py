"""Seeded real-turn audit; keep all attempts (including setup errors), never execute macros."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
import random
import re
import sqlite3
import sys
import tempfile
import time
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import olefile
import pymupdf
import requests
import xlrd
from docx import Document
from openpyxl import Workbook, load_workbook
from pptx import Presentation
from pptx.util import Inches
from pyopenvba import ExcelFile
from striprtf.striprtf import rtf_to_text

from test_tools_engines_live import Smoke, check, visible_reply

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from neveai.utils.generated_files import MIME_TYPES, build_generated_file

FORMATS = "docx xlsx xlsb xlsm txt srt db pdf pptx md doc rtf xls ppt json xml vtt".split()
MODEL = "local/Qwen3.5-9B-UD-Q4_K_XL"
# Genuine binary Office fixtures from Apache POI's public regression corpus.
# Hash before modifying fixed-width text in the known fixture stream.
LEGACY = {
    "doc": ("document/simple.doc", "WordDocument", b"This is a simple file created with Word 97-SR2.", "4876e828e62d490fa188c7c4e47013e2e0dfdf02f5903dfd374bc0d2b2049ca1", "docx"),
    "ppt": ("slideshow/basic_test_ppt_file.ppt", "PowerPoint Document", b"This is a test title", "e8fd4c38ad72ce3735acbca0b60dd5870fb60f819c169e3947d166f4f1bcc79d", "pptx"),
    "xls": ("spreadsheet/Simple.xls", "Workbook", b"replaceMe", "2b5ec8298bacffdca61c50f6f7607da0a4e63cf76fa011c62f203e6a66bc072a", "xlsx"),
}
EXTRA_MIME = {"db": "application/vnd.sqlite3", "vtt": "text/vtt", "doc": "application/msword",
              "ppt": "application/vnd.ms-powerpoint", "xls": "application/vnd.ms-excel"}


def scenario(fmt, i, seed):
    rng = random.Random(f"{seed}/{fmt}/{i}")
    a, b, c, d = [p + str(v) for p, v in zip("KGNP", rng.sample(range(100, 1000), 4))]
    text = rng.choice([f"{a} {b}", f"{b} {a}"])
    mode = ["read_k", "replace", "read_pair", "after", "before", "replace_g",
            "two_changes", "read_g", "extract", "format_specific"][i % 10]
    ext = LEGACY[fmt][-1] if fmt in LEGACY else fmt
    k = rng.choice(["Substitua", "Troque", "Replace"])
    def replace(x, y):
        return f'{k} "{x}" ' + ("with" if k == "Replace" else "por") + f' "{y}".'
    pa = f'Insira "{c}" depois de "{a}".'
    pb = f'Adicione "{c}" antes de "{a}".'
    op = mode
    if fmt in {"xlsm", "xlsb"} and mode in {"after", "before"}:
        pa = 'Na macro, ' + replace(a, f"{a} {c}")
        pb = 'Na macro, ' + replace(a, f"{c} {a}")
    ask = {
        "read_k": ("Leia o anexo. Qual é o código formado por K e três dígitos? Responda só o código.", a),
        "read_g": ("Qual código que começa por G consta no conteúdo anexado? Responda sem criar arquivo.", b),
        "read_pair": ("Quais são os dois códigos com três dígitos que começam por K e G no anexo? Não gere arquivo.", [a, b]),
        "replace": (replace(a, c), text.replace(a, c)),
        "replace_g": (replace(b, d), text.replace(b, d)),
        "after": (pa, text.replace(a, f"{a} {c}")),
        "before": (pb, text.replace(a, f"{c} {a}")),
        "two_changes": (f'Substitua no arquivo:\n- "{a}" por "{c}"\n- "{b}" por "{d}"', text.replace(a,c).replace(b,d)),
        "extract": ("Extraia os dois códigos K e G com três dígitos do anexo e devolva um arquivo TXT contendo ambos.", [a,b]),
        "format_specific": (replace(b, c), text.replace(b,c)),
    }
    prompt, want = ask[mode]
    if mode == "extract":
        ext = "txt"
    elif not mode.startswith("read"):
        if fmt in {"xlsm", "xlsb"}:
            if mode == "format_specific":
                prompt, op, want = "Faça uma cópia exata da planilha.", "copy", text
            elif mode not in {"after", "before"}:
                prompt = "Na macro, " + prompt
        elif mode == "format_specific" and fmt == "docx":
            prompt, op = f'Substitua "{b}" por "{c}" com controle de alterações.', "tracked"
        elif fmt in LEGACY:
            prompt += f" Autorizo a conversão para {ext.upper()}. Entregue a cópia editada nesse formato, preservando o restante."
    return dict(id=f"{fmt}-{i:03}", fmt=fmt, i=i, op=op, text=text, a=a, b=b, ext=ext,
                prompt=prompt, want=want, layout=rng.randrange(10000))


def fixture(s, cache):
    fmt, line, variant = s["fmt"], s["text"], s["layout"]
    buf = io.BytesIO()
    if fmt in LEGACY:
        rel, stream, old, sha, _ = LEGACY[fmt]
        path = cache / Path(rel).name
        if not path.exists():
            resp = requests.get("https://raw.githubusercontent.com/apache/poi/trunk/test-data/" + rel, timeout=20)
            resp.raise_for_status()
            check(hashlib.sha256(resp.content).hexdigest()==sha, "public fixture hash mismatch")
            path.write_bytes(resp.content)
        data = path.read_bytes()
        check(hashlib.sha256(data).hexdigest()==sha, "unexpected local fixture")
        buf = io.BytesIO(data)
        with olefile.OleFileIO(buf, write_mode=True) as f:
            raw = f.openstream(stream).read()
            check(raw.count(old)==(3 if fmt=="ppt" else 1), "unexpected binary fixture layout")
            f.write_stream(stream, raw.replace(old, line.encode().ljust(len(old))))
    elif fmt == "docx":
        doc = Document()
        doc.add_heading("Inventario", 1)
        p = doc.add_paragraph()
        cut = variant % len(line)
        p.add_run(line[:cut]).italic = bool(variant % 2)
        p.add_run(line[cut:])
        doc.save(buf)
    elif fmt == "xlsx":
        wb = Workbook()
        ws = wb.active
        ws["A1"] = "Inventario"
        ws.cell(2 + variant % 7, 1 + variant % 3, line)
        wb.create_sheet("Controle")["A1"] = "=1+2"
        wb.save(buf)
    elif fmt in {"xlsm","xlsb"}:
        code = {"name":"Mensagens","source":f'Option Explicit\nSub Teste()\n    MsgBox "{line}"\nEnd Sub'}
        return build_generated_file("QA."+fmt, json.dumps(code), fmt)[1]
    elif fmt == "pptx":
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_textbox(Inches(1), Inches(1+variant%3), Inches(5), Inches(1)).text = line
        deck.save(buf)
    elif fmt == "pdf":
        with pymupdf.open() as doc:
            doc.new_page().insert_text((40, 65+variant%120), line, fontsize=10+variant%6)
            return doc.tobytes()
    elif fmt == "db":
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("create table inventario(id integer primary key, valor text)")
            db.execute("insert into inventario values(?,?)", (variant+1, line))
            db.commit()
            return db.serialize()
    else:
        ts = f"00:00:{variant%48:02}"
        texts = {"txt": f"Inventario\n{line}\n", "md": f"# Inventario\n\n- **{line}**\n",
                 "json": json.dumps({"inventario":[{"id":variant, "valor":line}]}),
                 "xml": f'<inventario id="{variant}"><valor>{line}</valor></inventario>',
                 "rtf": r"{\rtf1\ansi{\b Inventario}\par " + line + "}",
                 "srt": f"1\n{ts},000 --> {ts},990\n{line}\n",
                 "vtt": f"WEBVTT\n\n{ts}.000 --> {ts}.990\n{line}\n"}
        return texts[fmt].replace("\n", "\r\n" if variant%2 else "\n").encode()
    return buf.getvalue()


def extract(data, fmt):
    buf = io.BytesIO(data)
    if fmt == "docx":
        with ZipFile(buf) as z:
            root = ET.fromstring(z.read("word/document.xml"))
            return "\n".join("".join(t.text or "" for t in p.findall(".//{*}t"))
                             for p in root.findall(".//{*}p"))
    if fmt == "pptx":
        return " ".join(sh.text for slide in Presentation(buf).slides for sh in slide.shapes if sh.has_text_frame)
    if fmt == "xlsx":
        wb = load_workbook(buf, read_only=True)
        try:
            return " ".join(str(x) for sheet in wb for row in sheet.values for x in row if x is not None)
        finally:
            wb.close()
    if fmt in {"xlsm","xlsb"}:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/("book."+fmt)
            p.write_bytes(data)
            with ExcelFile(p) as f:
                return "\n".join(f.vba_modules().values())
    if fmt == "pdf":
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            return " ".join(page.get_text() for page in doc)
    if fmt == "xls":
        w = xlrd.open_workbook(file_contents=data)
        return " ".join(str(v) for sh in w.sheets() for i in range(sh.nrows) for v in sh.row_values(i))
    if fmt in {"doc","ppt"}:
        with olefile.OleFileIO(buf) as f:
            return f.openstream(LEGACY[fmt][1]).read().decode("latin1")
    if fmt == "db":
        with closing(sqlite3.connect(":memory:")) as db:
            db.deserialize(data)
            db.execute("pragma trusted_schema=off")
            db.execute("pragma query_only=on")
            return " ".join(str(r[0]) for r in db.execute("select valor from inventario"))
    text = data.decode("utf-8-sig")
    if fmt == "json":
        return json.loads(text)["inventario"][0]["valor"]
    if fmt == "xml":
        return ET.fromstring(text).findtext("valor")
    if fmt == "rtf":
        return rtf_to_text(text)
    return text


def verify(s, smoke, before, source, answer, result):
    op, fmt, ext, want = s["op"], s["fmt"], s["ext"], s["want"]
    files = answer.get("files") or []
    reply = visible_reply(answer)
    check(answer.get("model")==MODEL, "wrong answer model")
    refusal = r"\b(?:nao (?:consigo|consegui|posso|tenho acesso|foi possivel|e possivel)|nenhum arquivo foi (?:criado|alterado|publicado)|cannot (?:edit|access|read)|unable to|no (?:file|attachment) (?:was|is) available)\b"
    check(reply and not re.search(refusal,reply), "empty reply or refusal")
    check(smoke.content(source["id"])==before, "original changed")
    if op.startswith("read"):
        check(not files, "unexpected file on a read")
        check(all(v.lower() in reply for v in (want if isinstance(want,list) else [want])), "incorrect read answer")
        if op == "read_k":
            check(reply.strip(" `*.") == want.lower(), "did not answer with only the requested code")
        return
    check(len(files)==1 and files[0].get("generated") and files[0]["id"]!=source["id"], "missing/wrong deliverable")
    check(Path(files[0]["name"]).suffix.lower()=="."+ext, "wrong result format")
    data = smoke.content(files[0]["id"])
    result["output_sha256"] = hashlib.sha256(data).hexdigest()
    result["validation"] = (files[0].get("meta") or {}).get("data",{}).get("document_edit",{}).get("validation")
    if fmt in LEGACY and op != "extract":
        receipt = (files[0].get("meta") or {}).get("data",{}).get("document_edit") or {}
        check(receipt.get("validation") == "verified_legacy_conversion"
              and receipt.get("source_file_id") == source["id"]
              and receipt.get("source_sha256") == hashlib.sha256(before).hexdigest()
              and receipt.get("output_sha256") == hashlib.sha256(data).hexdigest(),
              "no verified conversion linking actual source and output bytes")
        if fmt == "xls":
            legacy_book = xlrd.open_workbook(file_contents=before)
            modern_book = load_workbook(io.BytesIO(data), read_only=True)
            try:
                check(legacy_book.sheet_names() == modern_book.sheetnames, "lost or reordered worksheets")
                for old_sheet, sheet in zip(legacy_book.sheets(), modern_book):
                    original = {(r+1,c+1): cell.value for r in range(old_sheet.nrows)
                                for c,cell in enumerate(old_sheet.row(r)) if cell.value != ""}
                    expected = {pos: want if value == s["text"] else value for pos,value in original.items()}
                    result = {(cell.row,cell.column):cell.value for row in sheet for cell in row if cell.value is not None}
                    check(result == expected, "unrelated cells lost, moved or changed")
            finally:
                legacy_book.release_resources()
                modern_book.close()
    check(bool(re.search(r"arquiv|file|document|baix|download|pront|conclu|criad|editad|alterad|preparad|copi",reply)), "reply did not acknowledge deliverable")
    if op == "copy":
        check(data==before, "copy is not byte-identical")
        return
    if op == "tracked":
        with ZipFile(io.BytesIO(data)) as z:
            root = ET.fromstring(z.read("word/document.xml"))
            ns={"w":"http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            check("".join(n.text or "" for n in root.findall(".//w:del//w:delText",ns))==s["b"], "untracked deletion")
            check(bool(root.findall(".//w:ins",ns)), "no insertion revision")
            text="".join(n.text or "" for n in root.findall(".//w:t",ns))
    else:
        text = extract(data,ext)
    flat=" ".join(text.split())
    check(all(v in flat for v in (want if isinstance(want,list) else [want])), "wrong output content")
    if op!="extract":
        if fmt == ext and fmt in {"txt","md","json","xml","srt","vtt","rtf"}:
            # The sole change is inside an ASCII literal. Preserve the surrounding
            # syntax, cue metadata, style markup, BOM and exact line endings.
            check(data == before.replace(s["text"].encode(), want.encode(), 1),
                  "unrelated text/markup or line endings changed")
        if fmt == ext and fmt in {"docx","xlsx","pptx"}:
            allowed = {"docx":{"word/document.xml", "word/settings.xml"},
                       "xlsx":{"xl/worksheets/sheet1.xml", "xl/sharedStrings.xml"},
                       "pptx":{"ppt/slides/slide1.xml"}}[fmt]
            with ZipFile(io.BytesIO(before)) as old, ZipFile(io.BytesIO(data)) as new:
                check(set(old.namelist()) == set(new.namelist()), "Office parts lost or introduced")
                if fmt == "xlsx":
                    part = "xl/workbook.xml"
                    def without_recalc_flags(raw):
                        root = ET.fromstring(raw)
                        props = root.find("{*}calcPr")
                        if props is not None:
                            for key in ("forceFullCalc", "fullCalcOnLoad"):
                                props.attrib.pop(key, None)
                            if not props.attrib and not len(props):
                                root.remove(props)
                        return ET.canonicalize(ET.tostring(root, encoding="unicode"))
                    check(without_recalc_flags(old.read(part)) == without_recalc_flags(new.read(part)),
                          "workbook changed beyond recalc flags")
                    allowed.add(part)
                check(all(old.read(name)==new.read(name) for name in old.namelist() if name not in allowed),
                      "unrelated Office part changed")
        if fmt==ext=="db":
            with closing(sqlite3.connect(":memory:")) as db:
                db.deserialize(data)
                db.execute("pragma trusted_schema=off")
                db.execute("pragma query_only=on")
                check(db.execute("pragma integrity_check").fetchall()==[("ok",)], "SQLite integrity check failed")
                check(db.execute("select id,valor from inventario").fetchall()==[(s["layout"]+1,want)],
                      "unexpected row or primary key changed")
        for old in (s["a"],s["b"]):
            if old not in want:
                check(old not in flat, "original target still present")
        if fmt=="xlsx" and ext==fmt:
            check("=1+2" in text,"lost unrelated formula")
        if fmt in {"srt","vtt"} and ext==fmt:
            timing=lambda raw: re.findall(rb"\d\d:\d\d:\d\d[.,]\d\d\d",raw)
            check(timing(before)==timing(data),"changed cue times")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--seed",type=int,default=20261129)
    parser.add_argument("--formats",nargs="+",choices=FORMATS,default=FORMATS)
    parser.add_argument("--limit",type=int,default=100)
    parser.add_argument("--fixtures-only",action="store_true")
    parser.add_argument("--retry-failures",action="store_true")
    parser.add_argument("--round", default="", help="Independent ledger for a newly activated build")
    parser.add_argument("--keep-samples", action="store_true",
                        help="Keep the first verified synthetic edited pair per format, outside the chat library")
    args=parser.parse_args()
    if args.round and not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", args.round):
        parser.error("invalid round identifier")
    base=ROOT/"logs"/f"files-matrix-{args.seed}"
    directory=base/args.round if args.round else base
    directory.mkdir(exist_ok=True,parents=True)
    cache=base/"fixtures"
    cache.mkdir(exist_ok=True,parents=True)
    manifest=[scenario(fmt,i,args.seed) for i in range(100) for fmt in FORMATS]
    (directory/"scenarios.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf8")
    ledger=directory/"attempts.jsonl"
    latest={r["id"]:r for line in (ledger.read_text(encoding="utf8").splitlines() if ledger.exists() else []) if (r:=json.loads(line))}
    for s in manifest:
        if s["fmt"] not in args.formats or s["i"]>=args.limit:
            continue
        if not args.fixtures_only and (directory/"PAUSE").exists():
            raise SystemExit("Paused between cases; no test chat or task is open.")
        before=fixture(s,cache)
        check(s["text"] in extract(before,s["fmt"]), "invalid test fixture "+s["id"])
        if args.fixtures_only:
            continue
        if s["id"] in latest and (not args.retry_failures or latest[s["id"]]["status"]=="pass"):
            continue
        smoke=Smoke()
        result={"id":s["id"],"op":s["op"],"fmt":s["fmt"],"model":MODEL,"seed":args.seed,
                "source_sha256": hashlib.sha256(before).hexdigest(), "round":args.round}
        started=time.monotonic()
        try:
            smoke.connect(MODEL)
            fmt=s["fmt"]
            source=smoke.upload(s["id"]+"."+fmt,before,MIME_TYPES.get(fmt) or EXTRA_MIME[fmt],process=True)
            answer=smoke.turn(s["id"],s["prompt"],source,expect_file=not s["op"].startswith("read"))
            result.update(reply=answer.get("content"),answer_model=answer.get("model"),files=[f.get("name") for f in answer.get("files") or []])
            verify(s,smoke,before,source,answer,result)
            if args.keep_samples and s["op"]=="replace":
                sample=directory/"samples"/fmt
                if not sample.exists():
                    sample.mkdir(parents=True)
                    (sample/("original."+fmt)).write_bytes(before)
                    delivered=smoke.content(answer["files"][0]["id"])
                    check(hashlib.sha256(delivered).hexdigest()==result["output_sha256"], "sample digest mismatch")
                    (sample/("resultado."+s["ext"])).write_bytes(delivered)
            result["status"]="pass"
        except Exception as exc:
            result.update(status="fail" if "reply" in result else "infrastructure_or_ingestion",error=str(exc))
        finally:
            errors=smoke.cleanup()
            result.update(seconds=round(time.monotonic()-started,2))
            if errors:
                result.update(status="cleanup_error",cleanup=errors)
            with ledger.open("a",encoding="utf8") as out:
                out.write(json.dumps(result,ensure_ascii=False)+"\n")
            latest[s["id"]]=result
            print(s["id"],result["status"],result.get("error",""),flush=True)
        if result["status"] in {"cleanup_error", "infrastructure_or_ingestion"} and (
            errors or not smoke.chats and not smoke.files
            or "Generation active; refusing" in result.get("error","")
        ):
            raise SystemExit("Paused: check service/model availability and fixture cleanup.")
    print("fixtures verified" if args.fixtures_only else Counter(r["status"] for r in latest.values()))
    return 0 if args.fixtures_only or all(r["status"]=="pass" for r in latest.values()) else 1


if __name__=="__main__":
    raise SystemExit(main())
