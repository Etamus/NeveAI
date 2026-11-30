"""Offline single-candidate experiment; never writes a deliverable or calls the API."""

import argparse
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

import pymupdf
from lxml import etree
from pptx import Presentation

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from neveai.utils.document_edits import DocumentEditError, _xml, inspect_document
from neveai.utils.legacy_office import _preflight, _run, source_bytes
from neveai.utils.legacy_office_fidelity import _compare_render, _odf_body, compare_conversion, require


def _lines(page):
    for block in page.get_text("rawdict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            spans = line["spans"]
            chars = [c for span in spans for c in span["chars"]]
            yield line["dir"], chars


def _restore_tracking(root, before, after):
    runs = {}
    for p in root.findall(".//{*}sp/{*}txBody/{*}p"):
        if len(p.findall("{*}r")) != 1 or p.find("{*}br") is not None or p.find("{*}fld") is not None:
            continue
        text = p.findtext("{*}r/{*}t")
        props = p.find("{*}r/{*}rPr")
        if text and props is not None:
            runs.setdefault(text, []).append(props)

    used = set()
    for (direction, source), (other_dir, result) in zip(_lines(before), _lines(after), strict=True):
        text = "".join(c["c"] for c in source)
        require(direction == other_dir and text == "".join(c["c"] for c in result))
        if not any(abs(x-y) > 1 for a,b in zip(source,result) for x,y in zip(a["bbox"],b["bbox"])):
            continue
        # A bullet is painted outside the editable run. Never fit individual
        # glyphs or invent line breaks to make an unsupported shape pass.
        keys = [text] if text in runs else []
        stripped = text.lstrip()
        if stripped and not stripped[0].isalnum() and stripped[1:].lstrip() in runs:
            keys.append(stripped[1:].lstrip())
        require(direction == (1.0, 0.0) and len(keys) == 1 and len(runs[keys[0]]) == 1)
        key = keys[0]
        props = runs[key][0]
        require(len(key) >= 3 and key not in used and not props.get("spc"))
        used.add(key)
        deltas = [a["origin"][0]-b["origin"][0] for a,b in zip(source[-len(key):], result[-len(key):])]
        # DrawingML spc is tracking in hundredths of a point. One value for
        # the intact run, derived from the difference in its rendered advance.
        tracking = round(100 * (deltas[-1]-deltas[0]) / (len(deltas)-1))
        require(0 < abs(tracking) <= 50)
        props.set("spc", str(tracking))


def candidate(directory, snapshot):
    source, _ = _odf_body(directory / "before.odf", "ppt")
    names = [item[1] for item in source if item[0] == "slide"]
    require(names and all(names) and len(names) == len(set(names)) and len(names) <= 100)
    slides = Presentation(io.BytesIO(snapshot.data)).slides
    parts = {}
    with pymupdf.open(directory / "before.pdf") as left, pymupdf.open(directory / "after.pdf") as right:
        require(len(slides) == len(left) == len(right) == len(names))
        for slide, name, a, b in zip(slides, names, left, right):
            require(a.rect == b.rect and a.rect.get_area() < 2_000_000 and not a.get_image_info()
                    and not b.get_image_info() and a.get_drawings() == b.get_drawings())
            # Presentation.slide order resolves r:ids, independently of ZIP order or title.
            part = str(slide.part.partname).lstrip("/")
            root = _xml(snapshot.parts[part])
            common = root.find("{*}cSld")
            require(common is not None)
            common.set("name", name)
            _restore_tracking(root, a, b)
            parts[part] = etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)
    out = io.BytesIO()
    with ZipFile(io.BytesIO(snapshot.data)) as src, ZipFile(out, "w") as dst:
        for info in src.infolist():
            dst.writestr(info, parts.get(info.filename, snapshot.parts[info.filename]))
    return out.getvalue()


def _drift(source_pdf, candidate_pdf):
    pages = []
    with pymupdf.open(source_pdf) as source, pymupdf.open(candidate_pdf) as candidate_doc:
        for a, b in zip(source, candidate_doc, strict=True):
            deltas = []
            for (_, left), (_, right) in zip(_lines(a), _lines(b), strict=True):
                for x, y in zip(left, right, strict=True):
                    require(x["c"] == y["c"])
                    deltas.append(max(abs(p-q) for p,q in zip(x["bbox"], y["bbox"])))
            pages.append({"max_pt": round(max(deltas, default=0), 4), "over_one_pt": sum(d > 1 for d in deltas)})
    return pages


def probe(data):
    _preflight(data, "ppt", conversion=True)
    with tempfile.TemporaryDirectory(prefix="neve-ppt-repair-") as tmp:
        directory = Path(tmp)
        (directory / "input.ppt").write_bytes(data)
        _run(directory, "ppt", "verify")
        snapshot = inspect_document(source_bytes(directory / "converted.pptx"), "pptx")
        output = candidate(directory, snapshot)
        fixed = inspect_document(output, "pptx")
        check = directory / "check"
        check.mkdir()
        (check / "edited.pptx").write_bytes(output)
        _run(check, "ppt", "edited")
        for ext in ("pdf", "odf"):
            shutil.copyfile(directory / ("before."+ext), check / ("before."+ext))
            (check / ("edited."+ext)).rename(check / ("after."+ext))
        def names(path):
            return [s[1] for s in _odf_body(path, "ppt")[0] if s[0] == "slide"]
        report = {"source_names": names(check/"before.odf"), "stored_names": [s.name for s in Presentation(io.BytesIO(output)).slides],
                  "reopened_names": names(check/"after.odf"), "raw_drift": _drift(directory/"before.pdf", directory/"after.pdf"),
                  "candidate_drift": _drift(check/"before.pdf", check/"after.pdf")}
        for key, run in (("render", lambda: _compare_render(check/"before.pdf", check/"after.pdf")),
                         ("full_fidelity", lambda: compare_conversion(check, "ppt", data, fixed))):
            try:
                run()
                report[key] = "passed"
            except DocumentEditError as exc:
                report[key] = str(exc)
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ppt", type=Path)
    print(json.dumps(probe(source_bytes(parser.parse_args().ppt)), indent=2, ensure_ascii=True))
