"""One local OfficeAgent.NET capability: a reviewable literal Word replacement."""

import asyncio
from copy import deepcopy
import hashlib
from importlib import metadata
import io
import json
import os
from pathlib import Path
import re
import tempfile
import zipfile

from lxml import etree

from neveai.utils.document_edits import DocumentEditError, W, _office_parts, _xml
from neveai.utils.generated_files import MAX_OUTPUT_BYTES

VERSION = "1.3.2"
MAIN = "word/document.xml"
NS = "{%s}" % W
SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_MARKER = r"(?:track(?:ed)? changes|tracked revisions|controle de altera[çc][õo]es|altera[çc][õo]es (?:controladas|rastreadas)|revis[õo]es (?:controladas|rastreadas))"
_MODE = rf"(?:(?:com|with|using|use|usando|ativando)\s+)?{_MARKER}"
_QUOTED = r'["“]([^"“”\r\n]{1,1000})["”]'
_REPLACE = rf"(?:replace|substitua|troque)\s+{_QUOTED}\s+(?:with|by|por)\s+{_QUOTED}"
_INVALID = "O resultado do OfficeAgent nao confirmou a revisao solicitada; nenhum arquivo foi publicado."


def tracked_request(prompt):
    """Return literal user operands only, never instructions derived from an attachment/model."""
    prompt = str(prompt or "").strip()
    instructions = re.sub(r'["“][^"“”]*["”]', '""', prompt)
    if not re.search(rf"\b{_MARKER}\b", instructions, re.I):
        return None
    negated = rf"\b(?:without|sem|do not|don't|n[aã]o)\s+(?:(?:using|use|usar|usando|utilizar)\s+)?{_MARKER}\b"
    if not re.search(_MARKER, re.sub(negated, "", instructions, flags=re.I), re.I):
        return None
    if re.match(
        r"(?:explain|explique|describe|descreva|what (?:is|are)|o que |how (?:do|does)|como (?:usar|funciona))\b",
        instructions,
        re.I,
    ):
        return None
    for pattern in (rf"{_MODE}[:,]?\s+{_REPLACE}", rf"{_REPLACE}[,;]?\s+{_MODE}"):
        match = re.fullmatch(
            r"(?:(?:please|por favor),?\s+)?" + pattern + r"[.!]?", prompt, re.I
        )
        if match:
            old, new = match.groups()
            if (
                old.strip()
                and new.strip()
                and old != new
                and all(c.isprintable() for c in old + new)
            ):
                return [old, new]
    action = re.sub(_MARKER, "", instructions, flags=re.I)
    if not re.search(
        r"\b(?:replace|substitu\w*|troqu\w*|edit\w*|alter\w*|corrij\w*|revise|rewrite|reescrev\w*|add|insira|insert|remove|delete|apague|apply|aplique|enable|ative|make)\b",
        action,
        re.I,
    ) and not re.match(rf"(?:please\s+)?{_MODE}\b", instructions, re.I):
        return None
    raise DocumentEditError(
        'Para uma revisao Word, use: Substitua "antes" por "depois" com controle de alteracoes.'
    )


def _binary():
    try:
        if metadata.version("officeagent-mcp") == VERSION:
            from officeagent_mcp import executable

            binary = executable()
            if binary.is_file() and os.access(binary, os.X_OK):
                return binary
    except (ImportError, metadata.PackageNotFoundError):
        pass
    raise DocumentEditError(
        "Revisoes Word requerem o pacote opcional officeagent-mcp==1.3.2 em uma plataforma compativel."
    )


async def _call(binary, root, old, new):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    config = root / "config.json"
    config.write_text(
        json.dumps(
            {
                "OfficeAgent": {
                    "AllowCreation": False,
                    "FileSystemConnections": [
                        {
                            "ConnectionId": "work",
                            "RootPath": str(root / "work"),
                            "AllowedExtensions": [".docx"],
                            "DefaultChangeMode": "Tracked",
                        }
                    ],
                }
            }
        ),
        encoding="utf-8",
    )
    server = StdioServerParameters(
        command=str(binary),
        args=["--stdio", "--config", str(config)],
        cwd=root,
        env={"Logging__LogLevel__Default": "Warning"},
    )
    plan = [
        {"op": "changeText", "target": {"find": old}, "with": new, "mode": "Tracked"}
    ]
    with open(os.devnull, "w") as errlog:
        async with (
            stdio_client(server, errlog=errlog) as (reader, writer),
            ClientSession(reader, writer) as session,
        ):
            await session.initialize()
            result = await session.call_tool(
                "edit_document",
                {
                    "connectionId": "work",
                    "source": "source.docx",
                    "saveMode": "Replace",
                    "newName": "",
                    "planJson": json.dumps(plan),
                },
            )
    if result.isError or len(result.content) != 1:
        raise DocumentEditError(_INVALID)
    # The 1.3.2 MCP tool returns a JSON string containing the receipt JSON.
    return json.loads(json.loads(result.content[0].text))


def _target(snapshot, old):
    if snapshot.format != "docx":
        raise DocumentEditError("O controle de alteracoes requer um original DOCX.")
    matches = [item for item in snapshot.elements if old in item["text"]]
    if len(matches) != 1 or matches[0]["text"].find(old) != matches[0]["text"].rfind(
        old
    ):
        raise DocumentEditError("O texto original deve ocorrer exatamente uma vez.")
    item = matches[0]
    part, _, paragraph, nodes = snapshot.references[item["id"]]
    if (
        part != MAIN
        or paragraph.getparent().tag != NS + "body"
        or not item["editable"]
        or [c for c in paragraph if c.tag != NS + "pPr"] != [n.getparent() for n in nodes]
    ):
        raise DocumentEditError(
            "Selecione texto de um paragrafo simples do corpo do DOCX."
        )
    for node in nodes:
        run = node.getparent()
        if (
            run.tag != NS + "r"
            or [c.tag for c in run] not in ([NS + "t"], [NS + "rPr", NS + "t"])
            or len(node) or set(node.attrib) - {SPACE}
        ):
            raise DocumentEditError(
                "O trecho possui marcacao Word nao suportada para revisao."
            )
    return int(item["id"].rsplit(":p", 1)[1]), item["text"]


def _verified_runs(paragraph, original_runs, full_text, old, new):
    if isinstance(original_runs, etree._Element):
        original_runs = [original_runs]
    start = full_text.index(old)
    end = start + len(old)
    before, removed, after = [], [], []
    offset = 0
    for run in original_runs:
        value = run[-1].text or ""
        stop = offset + len(value)
        if stop <= start:
            before.append((run, value))
        elif offset >= end:
            after.append((run, value))
        else:
            lo, hi = max(0, start-offset), min(len(value), end-offset)
            if lo:
                before.append((run, value[:lo]))
            removed.append((run, value[lo:hi]))
            if hi < len(value):
                after.append((run, value[hi:]))
        offset = stop
    specs = ([("r", [pair]) for pair in before]
             + [("del", removed), ("ins", [(removed[0][0], new)])]
             + [("r", [pair]) for pair in after])
    runs = [c for c in paragraph if c.tag != NS + "pPr"]
    if len(runs) != len(specs):
        raise DocumentEditError(_INVALID)
    ids = set()
    for node, (kind, fragments) in zip(runs, specs):
        if node.tag != NS + kind or node.tail and node.tail.strip():
            raise DocumentEditError(_INVALID)
        if kind != "r":
            rid = node.get(NS + "id", "")
            if (
                set(node.attrib) != {NS + k for k in ("author", "id", "date")}
                or node.get(NS + "author") != "OfficeAgent"
                or not re.fullmatch(r"0|[1-9][0-9]{0,9}", rid)
                or rid in ids
                or not re.fullmatch(
                    r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", node.get(NS + "date", "")
                )
                or len(node) != len(fragments)
                or node.text
                or node[0].tail
            ):
                raise DocumentEditError(_INVALID)
            ids.add(rid)
        for run, (original, value) in zip([node] if kind == "r" else node, fragments):
            # Compare all attributes (including Word's session IDs), text and styling.
            expected = deepcopy(original)
            expected[-1].tag = NS + ("delText" if kind == "del" else "t")
            expected[-1].text = value
            if not len(run):
                raise DocumentEditError(_INVALID)
            if run[-1].get(SPACE) == "preserve":
                expected[-1].set(SPACE, "preserve")
            if value != value.strip() and run[-1].get(SPACE) != "preserve":
                raise DocumentEditError(_INVALID)
            if etree.tostring(run, method="c14n", exclusive=True) != etree.tostring(
                expected, method="c14n", exclusive=True
            ):
                raise DocumentEditError(_INVALID)
    return runs, ids


def apply_tracked_replacement(snapshot, operands):
    if (
        not isinstance(operands, list)
        or len(operands) != 2
        or operands[0] == operands[1]
        or not all(
            isinstance(s, str) and 0 < len(s) <= 1000 and s.strip() and s.isprintable()
            for s in operands
        )
    ):
        raise DocumentEditError("Substituicao de texto invalida.")
    old, new = operands
    index, full_text = _target(snapshot, old)
    binary = _binary()
    try:
        with tempfile.TemporaryDirectory(prefix="neve-word-revision-") as folder:
            root = Path(folder)
            work = root / "work"
            work.mkdir()
            path = work / "source.docx"
            path.write_bytes(snapshot.data)
            result = asyncio.run(
                asyncio.wait_for(_call(binary, root, old, new), timeout=40)
            )
            if path.stat().st_size > MAX_OUTPUT_BYTES:
                raise DocumentEditError(_INVALID)
            candidate = path.read_bytes()
        receipt = result["receipt"]
        if (
            result["committed"] is not True
            or result["isValid"] is not True
            or result["errors"]
            or result["outputName"] != "source.docx"
            or receipt["inputSha256"] != snapshot.digest
            or receipt["outputSha256"] != hashlib.sha256(candidate).hexdigest()
        ):
            raise DocumentEditError(_INVALID)
        original = _xml(snapshot.parts[MAIN])
        revised = _xml(_office_parts(candidate)[MAIN])
        p = list(original.iter(NS + "p"))[index]
        source_runs = p.findall(NS + "r")
        nodes, ids = _verified_runs(
            list(revised.iter(NS + "p"))[index], source_runs, full_text, old, new
        )
        if any(node.get(NS + "id") in ids for node in original.iter()):
            raise DocumentEditError(_INVALID)
        # The SDK also serializes settings, styles, and unrelated paragraphs.
        # Import only its verified revision sequence into the original tree.
        p[p.index(source_runs[0]) : p.index(source_runs[-1]) + 1] = [deepcopy(node) for node in nodes]
        body = etree.tostring(
            original.getroottree(),
            encoding="UTF-8",
            xml_declaration=True,
            standalone=True,
        )
        output = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(snapshot.data)) as src,
            zipfile.ZipFile(output, "w") as dst,
        ):
            dst.comment = src.comment
            for entry in src.infolist():
                dst.writestr(
                    entry,
                    body if entry.filename == MAIN else snapshot.parts[entry.filename],
                )
        data = output.getvalue()
        if len(data) > MAX_OUTPUT_BYTES:
            raise DocumentEditError(_INVALID)
    except DocumentEditError:
        raise
    except Exception as exc:
        raise DocumentEditError(_INVALID) from exc
    return data, {
        "validation": "verified_word_revision",
        "source_sha256": snapshot.digest,
        "output_sha256": hashlib.sha256(data).hexdigest(),
        "changed_elements": 1,
        "changed_parts": [MAIN],
        "warnings": [],
    }
