"""Opt-in supplement for one native-text PDF page with a merged, ruled table."""

import os
import subprocess
import sys
from threading import Lock, Timer

MAX_PDF_BYTES = 8 * 1024 * 1024
_MAX_PAGES = 100
_MAX_RULES = 2048
_MAX_SLOTS = 512
_MAX_OUTPUT = 64 * 1024
_MEMORY_BYTES = 256 * 1024 * 1024
_SECONDS = 5
_WORKER = Lock()


def _valid_input(pdf, page_number):
    return (
        type(pdf) is bytes
        and len(pdf) <= MAX_PDF_BYTES
        and pdf.startswith(b"%PDF-")
        and type(page_number) is int
        and 1 <= page_number <= _MAX_PAGES
    )


def extract_complex_table_html(pdf: bytes, *, page_number: int, enabled: bool = False) -> str | None:
    """Return supplementary HTML for a selected 1-based page, or None. Never replace page text."""
    if enabled is not True or sys.platform != "win32" or not _valid_input(pdf, page_number):
        return None
    if not _WORKER.acquire(blocking=False):
        return None
    try:
        with subprocess.Popen(
            [sys.executable, "-I", "-B", os.path.abspath(__file__), str(page_number)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ) as worker:
            # On Windows communicate(timeout=...) can block writing stdin before its timer.
            deadline = Timer(_SECONDS, worker.kill)
            deadline.start()
            try:
                data, _ = worker.communicate(pdf)
            finally:
                deadline.cancel()
                if worker.poll() is None:
                    worker.kill()
                deadline.join()
            if worker.returncode == 0 and 0 < len(data) <= _MAX_OUTPUT:
                return data.decode("utf-8")
    except (OSError, RuntimeError, subprocess.SubprocessError, UnicodeError):
        pass
    finally:
        _WORKER.release()
    return None


def _ruled_lines(page):
    lines = []
    for path in page.get_drawings():
        if path["type"] not in ("s", "fs") or path["stroke_opacity"] <= 0 or path["dashes"] != "[] 0":
            continue
        for item in path["items"]:
            if item[0] == "l":
                a, b = item[1:3]
                if abs(a.x - b.x) < 0.01 or abs(a.y - b.y) < 0.01:
                    lines.append((a, b))
            elif item[0] == "re":
                r = item[1]
                lines.extend(((r.tl, r.tr), (r.tr, r.br), (r.br, r.bl), (r.bl, r.tl)))
            if len(lines) > _MAX_RULES:
                return []
    return lines


def _table_html(page, table):
    from xml.etree import ElementTree as ET

    import pymupdf

    boxes = table.cells
    if table.header.external or not boxes or len(boxes) > _MAX_SLOTS:
        return b""
    xs = sorted({x for x0, _, x1, _ in boxes for x in (x0, x1)})
    ys = sorted({y for _, y0, _, y1 in boxes for y in (y0, y1)})
    cols, rows = len(xs) - 1, len(ys) - 1
    if min(rows, cols) < 2 or not len(boxes) < rows * cols <= _MAX_SLOTS:
        return b""  # No merged cell, or not a bounded grid.

    bounds = pymupdf.Rect(table.bbox)
    if any(bounds.intersects(img["bbox"]) for img in page.get_image_info()):
        return b""
    # A word crossing a rule can otherwise be split into two convincing, wrong values.
    cell_rects = [pymupdf.Rect(box) + (-0.5, -0.5, 0.5, 0.5) for box in boxes]
    for word in page.get_text("words"):
        rect = pymupdf.Rect(word[:4])
        if bounds.intersects(rect) and not any(cell.contains(rect) for cell in cell_rects):
            return b""

    values = table.extract()
    if len(values) != rows or any(len(row) != cols or not any(row) for row in values):
        return b""
    node = ET.Element("table")
    html_rows = [ET.SubElement(node, "tr") for _ in range(rows)]
    occupied = set()
    for x0, y0, x1, y1 in sorted(boxes, key=lambda box: (box[1], box[0])):
        r, c, end_r, end_c = ys.index(y0), xs.index(x0), ys.index(y1), xs.index(x1)
        slots = {(i, j) for i in range(r, end_r) for j in range(c, end_c)}
        value = values[r][c]
        if not slots or occupied.intersection(slots) or value is None or "\ufffd" in value:
            return b""
        occupied.update(slots)
        cell = ET.SubElement(html_rows[r], "td")
        if end_r - r > 1:
            cell.set("rowspan", str(end_r - r))
        if end_c - c > 1:
            cell.set("colspan", str(end_c - c))
        cell.text = value
    if len(occupied) != rows * cols:
        return b""  # A missing rectangle is not evidence of a span.
    data = ET.tostring(node, encoding="utf-8", method="html")
    return data if len(data) <= _MAX_OUTPUT else b""


def _worker(page_number):
    from importlib.metadata import version

    import win32api
    import win32job

    # Keep the job handle alive for the parse; never parse without the hard limit.
    job = win32job.CreateJobObject(None, "")
    kind = win32job.JobObjectExtendedLimitInformation
    limits = win32job.QueryInformationJobObject(job, kind)
    limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY
    limits["ProcessMemoryLimit"] = _MEMORY_BYTES
    win32job.SetInformationJobObject(job, kind, limits)
    win32job.AssignProcessToJobObject(job, win32api.GetCurrentProcess())

    pdf = sys.stdin.buffer.read(MAX_PDF_BYTES + 1)
    if not _valid_input(pdf, page_number) or version("PyMuPDF") != "1.26.6":
        return b""
    import pymupdf

    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        if (
            not doc.is_pdf or doc.needs_pass or doc.is_repaired
            or not page_number <= len(doc) <= _MAX_PAGES or doc.metadata.get("encryption")
        ):
            return b""
        page = doc[page_number - 1]
        if page.rotation:
            return b""
        lines = _ruled_lines(page)
        if not lines:
            return b""
        # Default graphics clustering can invent the missing corner of a ragged table.
        found = page.find_tables(
            strategy="lines_strict", paths=[], add_lines=lines,
            snap_tolerance=0.5, join_tolerance=0.5, intersection_tolerance=0.5,
        )
        if not found or len(found.tables) != 1:
            return b""
        return _table_html(page, found.tables[0])


if __name__ == "__main__":
    # Reserve the response pipe; neither native diagnostics nor PDF text belong in logs.
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as response:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        response.write(_worker(int(sys.argv[1])))
