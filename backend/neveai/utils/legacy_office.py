"""Read binary Office documents; never substitute a text rebuild for conversion."""

import hashlib
import io
import os
import re
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from neveai.utils.document_edits import DocumentEditError, inspect_document
from neveai.utils.generated_files import MAX_OUTPUT_BYTES

FORMATS = {"doc": "docx", "xls": "xlsx", "ppt": "pptx"}
PROGRAM = Path(__file__).resolve().parents[3] / ".cache/legacy-office/program"
STREAMS = {"doc": {"WordDocument", "0Table", "1Table", "\x01CompObj"},
           "ppt": {"PowerPoint Document", "Current User"}, "xls": {"Workbook", "Book"}}
METADATA = {"\x05SummaryInformation", "\x05DocumentSummaryInformation"}


def source_bytes(path):
    with Path(path).open("rb") as handle:
        data = handle.read(MAX_OUTPUT_BYTES + 1)
    if not data or len(data) > MAX_OUTPUT_BYTES:
        raise DocumentEditError("O arquivo legado esta vazio ou excede 32 MB.")
    return data


def _preflight(data, fmt, *, conversion=False):
    import olefile

    if fmt not in FORMATS or not data.startswith(olefile.MAGIC) or len(data) > MAX_OUTPUT_BYTES:
        raise DocumentEditError("O arquivo nao e um documento Office binario suportado.")
    try:
        with olefile.OleFileIO(io.BytesIO(data), raise_defects=olefile.DEFECT_INCORRECT) as storage:
            entries = storage.listdir(storages=True)
            if fmt == "doc" and ["ObjectPool"] in entries and storage.get_type("ObjectPool") == olefile.STGTY_STORAGE:
                entries.remove(["ObjectPool"])  # Nonempty pools still fail on their child paths.
            if (not any(entry in entries for entry in {
                    "doc": [["WordDocument"]], "ppt": [["PowerPoint Document"]], "xls": [["Workbook"], ["Book"]]
                    }[fmt]) or any(len(e) != 1 or e[0] not in STREAMS[fmt] | METADATA for e in entries)):
                raise DocumentEditError("Projeto, objeto incorporado ou fluxo legado nao verificavel.")
            if conversion and fmt == "xls":
                from neveai.utils.legacy_office_fidelity import validate_biff
                validate_biff(storage.openstream("Workbook" if storage.exists("Workbook") else "Book").read())
            if conversion and fmt == "doc":
                from neveai.utils.legacy_office_fidelity import word97_body
                word97_body(storage)
    except DocumentEditError:
        raise
    except (OSError, ValueError) as exc:
        raise DocumentEditError("O conteiner Office legado esta corrompido.") from exc


def _run(directory, fmt, mode):
    python, office = PROGRAM / "python.exe", PROGRAM / "soffice.bin"
    if not python.is_file() or not office.is_file():
        raise DocumentEditError("O conversor privado do projeto nao esta disponivel.")
    pipe = "neve_" + uuid.uuid4().hex
    profile = directory / "profile"
    (profile / "user").mkdir(parents=True)
    (profile / "user/registrymodifications.xcu").write_text(
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
        '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
        '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>'
        '<prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop>'
        '<prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>'
        '<prop oor:name="DisableActiveContent" oor:op="fuse"><value>true</value></prop></item></oor:items>',
        encoding="utf-8")
    scratch = directory / "tmp"
    scratch.mkdir()
    options = {"cwd": directory, "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
               "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
               "env": {**{k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "PYTHONHOME", "URE_BOOTSTRAP"}},
                       "TMP": str(scratch), "TEMP": str(scratch), "PYTHONNOUSERSITE": "1"}}
    base = [str(office), "-env:UserInstallation=" + profile.as_uri(), "--headless", "--nologo",
            "--norestore", "--nodefault", "--nofirststartwizard"]
    args = [*base, f"--accept=pipe,name={pipe};urp;StarOffice.ServiceManager"]
    process = subprocess.Popen(args, **options)
    try:
        with subprocess.Popen([str(python), str(Path(__file__).with_name("legacy_office_worker.py")),
                               str(directory), pipe, fmt, mode], **options) as worker:
            try:
                deadline, restarted = time.monotonic() + 60, False
                while worker.poll() is None and time.monotonic() < deadline:
                    # A new profile can cause a one-time restart request.
                    if process.poll() == 81 and not restarted:
                        restarted = True
                        process = subprocess.Popen(args, **options)
                    time.sleep(0.1)
                if worker.poll() != 0:
                    raise DocumentEditError("O conversor privado nao conseguiu verificar o documento.")
            finally:
                if worker.poll() is None:
                    worker.kill()
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()


def read_legacy(path, fmt):
    data = source_bytes(path)
    _preflight(data, fmt)
    if fmt == "xls":
        import xlrd

        book = xlrd.open_workbook(file_contents=data, on_demand=True, ragged_rows=True)
        try:
            sections = []
            size = 0
            for sheet in book.sheets():
                lines = []
                for row in range(sheet.nrows):
                    line = " | ".join(str(v) for v in sheet.row_values(row))
                    size += len(line) + 1
                    if size > 4_000_000:
                        raise DocumentEditError("A planilha excede o limite de leitura.")
                    if line.strip():
                        lines.append(line)
                sections.append((sheet.name, "\n".join(lines)))
            return sections
        finally:
            book.release_resources()
    with tempfile.TemporaryDirectory(prefix="neve-legacy-read-") as tmp:
        directory = Path(tmp)
        (directory / ("input." + fmt)).write_bytes(data)
        _run(directory, fmt, "read")
        snapshot = inspect_document(source_bytes(directory / ("converted." + FORMATS[fmt])), FORMATS[fmt])
        sections = {}
        for item in snapshot.elements:
            part = snapshot.references[item["id"]][0]
            sections.setdefault(part, []).append(item["text"])
        return [(part, "\n".join(lines)) for part, lines in sections.items()]


class LegacyLoader:
    def __init__(self, path, fmt):
        self.path, self.fmt = path, fmt

    def load(self):
        from langchain_core.documents import Document

        return [Document(page_content=text, metadata={"source": self.path, "section": label})
                for label, text in read_legacy(self.path, self.fmt) if text.strip()]


def conversion_instruction(prompt, fmt):
    """Consume the whole direction. Quoted operands and model output cannot grant consent."""
    ext = FORMATS[fmt]
    from neveai.utils.document_edit_planner import parse_anchored_insertion, parse_quoted_replacement

    obj = r"(?:\s+(?:o arquivo|o anexo|o documento|a planilha|a apresenta[\u00e7c][\u00e3a]o|a c[o\u00f3]pia(?: editada)?))?"
    eng = r"(?:\s+(?:it|the (?:file|attachment|document|(?:edited )?copy)))?"
    direction = (rf"(?:autorizo (?:a )?convers[a\u00e3]o para|converta{obj} para|salve{obj} (?:como|em)|"
                 rf"i authori[sz]e (?:the )?conversion to|convert{eng} to|save{eng} as)"
                 rf"\s+(?:formato\s+)?\.?{ext}\b")
    delivery = (r"(?:[.!]\s*(?:entregue|devolva) a c[o\u00f3]pia(?: editada)? nesse formato"
                r"(?:,\s*preservando o restante)?)?[.!]?")
    text = str(prompt or "").strip()
    # Only a full directive outside a complete literal edit is consent. Never
    # search arbitrary prose (including comments, quotations or negatives).
    join = r"(?:[.;!,]\s*|\s+(?:e|and|then)\s+|\s+)"
    for pattern in (direction + delivery, direction + join + r"(?P<edit>.+)",
                    r"(?P<edit>.+?)" + join + direction + delivery):
        match = re.fullmatch(pattern, text, re.I | re.S)
        if not match:
            continue
        edit = (match.groupdict().get("edit") or "").strip()
        if (not edit or parse_anchored_insertion(edit)
                or re.match(r'^(?:troque|substitua|replace)\s+["\u201c]', edit, re.I)
                and parse_quoted_replacement(edit)
                or re.fullmatch(r"(?:substitua|troque|replace)[^:\n]*:\s*\n"
                                r'(?:\s*[-*]\s*"[^"\n]+"\s+(?:por|with)\s+"[^"\n]*"\s*){2,}', edit, re.I)):
            return edit
    raise DocumentEditError(f"A conversao exige autorizacao explicita para {ext.upper()} e uma edicao literal.")


def legacy_plan(prompt, sources, count):
    from neveai.utils.document_edit_intent import _instruction, derivative_requested, edits_attachment

    legacy = [s for s in sources if Path(s["name"]).suffix.lower()[1:] in FORMATS]
    if not legacy:
        return None
    # Independent extracts/reports remain derivatives, never called verified conversions.
    request = _instruction(prompt)
    if (not edits_attachment(prompt) and derivative_requested(prompt)
            and not re.search(r"\b(?:convert\w*|conversao|conversion|salve|save)\b", request)
            and re.search(r"\b(?:extraia|extract|resuma|summari[sz]e|resumo|summary|relat[o\u00f3]rio|report)\b",
                          request, re.I)):
        return None
    if len(sources) != 1 or count != 1:
        raise DocumentEditError("A conversao exige um unico arquivo legado.")
    src = legacy[0]
    fmt = Path(src["name"]).suffix.lower()[1:]
    conversion_instruction(prompt, fmt)
    return {"operation": "convert", "edit_mode": "patch", "output_format": FORMATS[fmt],
            "legacy_source": fmt, "preserve_attachment_edit": True, "source_payloads": sources,
            "filename": f"{Path(src['name']).stem}-editado.{FORMATS[fmt]}"}


def verified_conversion(data, fmt, prompt, digest):
    from neveai.utils.document_edit_planner import anchored_insertion, listed_replacements, quoted_replacement
    from neveai.utils.document_edits import apply_document_edits
    from neveai.utils.legacy_office_fidelity import compare_conversion, compare_edited_pages

    if not digest or hashlib.sha256(data).hexdigest() != digest:
        raise DocumentEditError("O arquivo legado mudou desde a inspecao.")
    instruction = conversion_instruction(prompt, fmt)
    _preflight(data, fmt, conversion=True)
    with tempfile.TemporaryDirectory(prefix="neve-legacy-convert-") as tmp:
        directory = Path(tmp)
        (directory / ("input." + fmt)).write_bytes(data)
        _run(directory, fmt, "verify")
        snapshot = inspect_document(source_bytes(directory / ("converted." + FORMATS[fmt])), FORMATS[fmt])
        compare_conversion(directory, fmt, data, snapshot)
        output, changed = snapshot.data, 0
        if instruction:
            changes = (anchored_insertion(snapshot, instruction) or listed_replacements(snapshot, instruction)
                       or quoted_replacement(snapshot, instruction))
            if not changes or any(x.get("value_type", "text") != "text" for x in changes):
                raise DocumentEditError("A edicao literal nao pode ser verificada.")
            output, receipt = apply_document_edits(snapshot, changes)
            changed = receipt["changed_elements"]
            check_dir = directory / "check"
            check_dir.mkdir()
            (check_dir / ("edited." + FORMATS[fmt])).write_bytes(output)
            _run(check_dir, fmt, "edited")
            compare_edited_pages(directory / "after.pdf", check_dir / "edited.pdf", changes)
            if fmt == "ppt":
                from neveai.utils.legacy_office_fidelity import compare_edited_slides
                compare_edited_slides(directory / "before.odf", check_dir / "edited.odf", changes)
    return output, {"validation": "verified_legacy_conversion", "source_sha256": digest,
                    "converted_sha256": snapshot.digest, "output_sha256": hashlib.sha256(output).hexdigest(),
                    "changed_elements": changed, "warnings": []}, snapshot
