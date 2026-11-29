"""Render report data with a fixed local template. Never evaluate document input."""

import hashlib
import json
import math
import re


TEMPLATE = b"""
#set page(paper: "a4", margin: (x: 20mm, top: 18mm, bottom: 20mm), numbering: "1")
#set text(size: 10.5pt, fill: rgb("242a31"))
#set par(leading: 0.66em)
#show heading.where(level: 1): it => block(above: 12pt, below: 8pt, text(fill: rgb("203f59"), size: 21pt, weight: "bold", it.body))
#show heading.where(level: 2): it => block(above: 9pt, below: 5pt, text(fill: rgb("2a5c66"), size: 14pt, weight: "bold", it.body))
#show heading: set text(fill: rgb("204763"))
#let blocks = json(bytes(sys.inputs.at("blocks")))
#for b in blocks {
  if b.kind == "heading" {
    heading(level: b.level, text(b.value))
  } else if b.kind == "table" {
    let cells = b.rows.map(row => row.map(v => text(v))).flatten()
    block(width: 100%, breakable: true, {
      set text(size: if b.width > 5 { 8pt } else { 9pt })
      table(columns: (1fr,) * b.width, align: left,
        inset: (x: 4pt, y: 4pt), stroke: none,
        fill: (x,y) => if y == 0 { rgb("dbe8ef") } else if calc.odd(y) { rgb("f4f6f8") },
        table.header(..cells.slice(0,b.width).map(v => strong(v))), ..cells.slice(b.width))
    })
  } else if b.kind == "chart" {
    strong(text(b.title))
    for entry in b.entries {
      grid(columns: (2fr, 3fr, 1fr), gutter: 6pt, align: horizon,
        text(size: 9pt, entry.label),
        rect(width: entry.share * 100%, height: 6pt, fill: rgb("337b87"), stroke: none),
        align(right, text(size: 9pt, entry.display)))
      v(2pt)
    }
  } else if b.kind == "code" {
    block(width: 100%, inset: 7pt, radius: 3pt, fill: rgb("f2f4f5"), raw(b.value, block: true))
  } else if b.kind == "bullet" {
    list.item(text(b.value))
  } else {
    par(text(b.value))
  }
}
"""


def report_blocks(content):
    from neveai.utils.generated_files import _markdown_rows, _strip_inline_markdown

    lines = content.splitlines()
    blocks, index = [], 0
    while index < len(lines):
        line = lines[index].strip()
        if line.startswith("```"):
            start = index + 1
            index = start
            while index < len(lines) and not lines[index].strip().startswith("```"):
                index += 1
            value = "\n".join(lines[start:index])
            blocks.append(_chart(value) if line == "```neve-chart" else {"kind": "code", "value": value})
        elif table := _markdown_rows(lines, index):
            rows, index = table
            width = max(map(len, rows))
            if width > 64 or width * len(rows) > 20_000:
                raise ValueError("Table exceeds the bounded PDF layout budget")
            # Repeat the identifying column across panels instead of squeezing a wide sheet onto A4.
            panels = [list(range(width))] if width <= 6 else (
                [0, *range(first, min(width, first + 5))] for first in range(1, width, 5)
            )
            for columns in panels:
                blocks.append({"kind": "table", "width": len(columns),
                               "rows": [[row[c] if c < len(row) else "" for c in columns] for row in rows]})
            continue
        elif heading := re.match(r"^(#{1,6})\s+(.+)$", line):
            blocks.append({"kind": "heading", "level": len(heading[1]),
                           "value": _strip_inline_markdown(heading[2])})
        elif line:
            bullet = re.match(r"^[-*+]\s+(.+)$", line)
            blocks.append({"kind": "bullet" if bullet else "paragraph",
                           "value": _strip_inline_markdown(bullet[1] if bullet else line)})
        index += 1
    return blocks


def _chart(value):
    from neveai.utils.generated_files import GeneratedFileError

    try:
        spec = json.loads(value)
        title = spec["title"]
        rows = spec["rows"]
        if not isinstance(title, str) or not isinstance(rows, list) or not 1 <= len(rows) <= 32:
            raise ValueError
        entries = []
        for label, number in rows:
            if not isinstance(label, str) or type(number) not in (int, float) or not math.isfinite(number) or number < 0:
                raise ValueError
            entries.append({"label": label, "display": str(number), "value": number})
        peak = max(row["value"] for row in entries) or 1
        for row in entries:
            row["share"] = row.pop("value") / peak
        return {"kind": "chart", "title": title, "entries": entries}
    except (TypeError, KeyError, ValueError, OverflowError) as exc:
        raise GeneratedFileError("Grafico invalido: informe um titulo e ate 32 pares de rotulo e valor nao negativo.") from exc


def report_record(data, source):
    return {"version": 1, "sha256": hashlib.sha256(data).hexdigest(), "markdown": source}


def verified_source(record, data):
    if (isinstance(record, dict) and record.get("version") == 1
            and isinstance(record.get("markdown"), str)
            and record.get("sha256") == hashlib.sha256(data).hexdigest()):
        return record["markdown"]
    return None


def apply_report_edits(snapshot, changes):
    from neveai.utils.document_edits import inspect_document, apply_document_edits
    from neveai.utils.generated_files import _build_pdf

    source = inspect_document(snapshot.parts["report_markdown"].encode("utf-8"), "md")
    new_text, report = apply_document_edits(source, changes)
    markdown = new_text.decode("utf-8")
    data = _build_pdf(markdown)
    report.update(source_sha256=snapshot.digest, output_sha256=hashlib.sha256(data).hexdigest(),
                  validation="report_source_patch", warnings=["O relatorio foi repaginado a partir da fonte editavel."])
    return data, report, markdown


def build_report_pdf(content):
    import typst

    data, warnings = typst.compile_with_warnings(
        TEMPLATE, sys_inputs={"blocks": json.dumps(report_blocks(content), ensure_ascii=False)}
    )
    if any("glyph" in str(w.message).lower() for w in warnings):
        raise ValueError("Missing glyph in report")
    return data
