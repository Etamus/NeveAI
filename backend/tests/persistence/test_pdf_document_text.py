import gc
import os
import threading
import time
import weakref
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from fpdf import FPDF
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter

from neveai.retrieval.loaders.main import Loader
from neveai.retrieval.pdf_layout import repair_pdf_content
from neveai.utils import pdf_document_text as pdf
from neveai.utils.pdf_read_cache import PdfReadCache


def write_pdf(path, *pages):
    doc = FPDF(unit="pt", format=(300, 400))
    doc.set_auto_page_break(False)
    doc.set_compression(False)
    doc.set_creation_date(datetime(2025, 1, 2, tzinfo=timezone.utc))
    doc.set_title("Original title")
    doc.set_author("Author")
    for contents in pages:
        doc.add_page()
        doc.set_font("Helvetica", size=12)
        if callable(contents):
            contents(doc)
        elif contents:
            doc.text(18, 24, contents)
    doc.output(path)
    return path


def scan(doc):
    doc.image(Image.new("RGB", (20, 20), (234, 16, 38)), x=0, y=0, w=300, h=400)


def mixed(doc):
    doc.image(Image.new("RGB", (20, 20), (234, 16, 38)), x=15, y=50, w=270, h=300)
    doc.text(18, 24, "Native heading")
    doc.text(30, 140, "Repeat")
    doc.text(18, 385, "Native footer")


def hit(array, text, y=0.5, score=0.95, x=0.1):
    h, w = array.shape[:2]
    return [[[int((x + dx) * w), int((y + dy) * h)]
             for dx, dy in ((0, -0.015), (0.12, -0.015), (0.12, 0.015), (0, 0.015))],
            text, score]


def forbid_ocr(*args, **kwargs):
    pytest.fail("A native-only read tried to render or load OCR")


def load(path, mode="page", **kwargs):
    return Loader(PDF_LOADER_MODE=mode, **kwargs).load(path.name, "application/pdf", str(path))


def test_native_metadata_labels_single_mode_no_renderer(tmp_path, monkeypatch):
    import pypdfium2
    from langchain_community.document_loaders import PyPDFLoader
    src = write_pdf(tmp_path / "labeled.pdf", "Line one", "Line two")
    writer = PdfWriter(clone_from=src)
    writer.set_page_label(0, 1, style="/r")
    path = tmp_path / "extensionless"
    writer.write(path)
    monkeypatch.setattr(pdf, "_get_ocr_engine", forbid_ocr)
    monkeypatch.setattr(pypdfium2, "PdfDocument", forbid_ocr)
    for mode in ("page", "single"):
        docs = load(path, mode)
        old = PyPDFLoader(str(path), mode=mode).load()
        assert [(d.page_content, d.metadata) for d in docs] == [(d.page_content, d.metadata) for d in old]
    assert [d.metadata["page_label"] for d in load(path)] == ["i", "ii"]
    assert pdf.read_pdf_document(path)["pages"][1]["number"] == 2


def test_mixed_positioned_dedup_and_rgb(tmp_path, monkeypatch):
    path = write_pdf(tmp_path / "mixed.pdf", mixed, "Digital next page")
    def engine(image):
        assert tuple(image[image.shape[0] // 2, image.shape[1] // 2]) == (234, 16, 38)
        # Include a noisy footer and a split native text layer. "Repeat" really
        # does also occur in the scan at a different position and must survive.
        return [hit(image, "Native f00ter", 0.96, 0.2), hit(image, "Repeat", 0.34),
                hit(image, "Native heading", 0.06), hit(image, "Repeat", 0.71),
                hit(image, "Scanned body", 0.49)], None
    factory = Mock(return_value=engine)
    monkeypatch.setattr(pdf, "_get_ocr_engine", factory)
    result = pdf.read_pdf_document(path, strict=False)
    page = result["pages"][0]
    assert result["partial_pages"] == [] and result["ocr_pages"] == [1]
    assert page["text"].splitlines() == ["Native heading", "Repeat", "Scanned body", "Repeat", "Native footer"]
    assert page["bbox_space"] == "normalized_top_left"
    assert [b["source"] for b in page["blocks"]] == ["native", "native", "ocr", "ocr", "native"]
    assert all(0 <= v <= 1 for b in page["blocks"] for v in b["bbox"])
    assert page["blocks"][2]["bbox"][1] == pytest.approx(0.475, abs=0.002)
    assert result["pages"][1]["text"] == "Digital next page"
    assert factory.call_count == 1


def test_rotated_crop_boxes_use_display_coordinates(tmp_path, monkeypatch):
    source = write_pdf(tmp_path / "source.pdf", mixed)
    path = tmp_path / "rotated.pdf"
    writer = PdfWriter(clone_from=source)
    writer.pages[0].cropbox.lower_left = (10, 8)
    writer.pages[0].rotate(90)
    writer.write(path)
    monkeypatch.setattr(pdf, "_get_ocr_engine", lambda: lambda a: ([hit(a, "Rotated body", x=0.45)], None))
    page = pdf.read_pdf_document(path, strict=False)["pages"][0]
    boxes = {page["text"][b["start"]:b["end"]]: b["bbox"] for b in page["blocks"]}
    assert boxes["Native heading"][0] > 0.90 and boxes["Native footer"][2] < 0.10
    assert boxes["Rotated body"][0] == pytest.approx(0.45, abs=0.005)


def test_full_bleed_image_native_echo_kept_once(tmp_path, monkeypatch):
    def layered(doc):
        scan(doc)
        doc.text(30, 140, "Original reference")
    path = write_pdf(tmp_path / "full-bleed.pdf", layered)
    def engine(a):
        return [hit(a, "Original referencc", 0.34), hit(a, "Original reference", 0.74)], None
    monkeypatch.setattr(pdf, "_get_ocr_engine", lambda: engine)
    result = pdf.read_pdf_document(path, strict=False)
    assert result["pages"][0]["text"].splitlines() == ["Original reference", "Original reference"]
    assert [b["source"] for b in result["pages"][0]["blocks"]] == ["native", "ocr"]


def test_logo_and_searchable_background_skip_model(tmp_path, monkeypatch):
    def logo(doc):
        doc.text(18, 24, "Digital report")
        doc.image(Image.new("RGB", (20, 20)), x=250, y=10, w=15, h=15)
    def searchable(doc):
        scan(doc)
        for i in range(16):
            doc.text(18, 18 + i * 24, f"Already searchable digital text line {i}.")
        doc.image(Image.new("RGB", (20, 20)), x=250, y=10, w=15, h=15)
    path = write_pdf(tmp_path / "layered.pdf", logo, searchable, "")
    monkeypatch.setattr(pdf, "_get_ocr_engine", forbid_ocr)
    result = pdf.read_pdf_document(path, strict=False)
    assert result["ocr_pages"] == result["partial_pages"] == []
    assert "line 15" in result["pages"][1]["text"]
    assert result["pages"][2]["text"] == ""
    # The existing explicit image option still includes small visible images.
    monkeypatch.setattr(pdf, "_get_ocr_engine", lambda: lambda a: ([hit(a, "Logo", 0.044, x=0.82)], None))
    assert "Logo" in load(path, PDF_EXTRACT_IMAGES=True)[0].page_content


def test_dense_native_margin_does_not_hide_scan_body(tmp_path, monkeypatch):
    def sidebar(doc):
        scan(doc)
        doc.set_font("Helvetica", size=7)
        for i in range(32):
            doc.text(5, 9 + i * 12, f"Margin line {i}")
    path = write_pdf(tmp_path / "sidebar.pdf", sidebar)
    monkeypatch.setattr(pdf, "_get_ocr_engine", lambda: lambda a: ([hit(a, "Image body", x=0.55)], None))
    doc = load(path)[0]
    assert "Margin line 31" in doc.page_content and "Image body" in doc.page_content


def test_partial_pages_keep_trusted_lines_and_edit_refuses(tmp_path, monkeypatch):
    from neveai.utils.document_edits import inspect_document
    path = write_pdf(tmp_path / "partial.pdf", "Before", scan, "After")
    def engine(image):
        return [hit(image, "Readable"), hit(image, "Guess", 0.65, 0.4)], None
    monkeypatch.setattr(pdf, "_get_ocr_engine", lambda: engine)
    docs = load(path)
    assert [d.page_content for d in docs] == ["Before", "Readable", "After"]
    assert all(d.metadata["partial_pages"] == "2" for d in docs)
    assert docs[1].metadata["extraction_issue"] == "low_confidence"
    assert docs[1].metadata["page"] == 1 and docs[1].metadata["ocr_confidence"] == 0.95
    single = load(path, "single")[0]
    assert single.page_content == "Before\n\fReadable\n\fAfter"
    assert single.metadata["partial_pages"] == single.metadata["ocr_pages"] == "2"
    with pytest.raises(ValueError, match="confianca na pagina 2"):
        inspect_document(path.read_bytes(), "pdf")


@pytest.mark.parametrize("at_init", [False, True])
def test_unavailable_engine_keeps_every_native_page(tmp_path, monkeypatch, at_init):
    path = write_pdf(tmp_path / "unavailable.pdf", mixed, scan, "Later")
    def missing(*_):
        raise ImportError("test")
    factory = Mock(side_effect=missing if at_init else None, return_value=Mock(side_effect=missing))
    monkeypatch.setattr(pdf, "_get_ocr_engine", factory)
    docs = load(path)
    assert all(d.metadata["partial_pages"] == "1,2" for d in docs)
    assert "Native footer" in docs[0].page_content and docs[2].page_content == "Later"
    assert docs[1].page_content == "" and docs[1].metadata["extraction_issue"] == "ocr_unavailable"
    assert factory.call_count == 1
    if not at_init:
        assert factory.return_value.call_count == 1


@pytest.mark.parametrize("limit", ["MAX_PDF_BYTES", "MAX_PAGES", "MAX_SOURCE_CHARS"])
def test_large_chat_pdf_keeps_native_without_render(tmp_path, monkeypatch, limit):
    import pypdfium2
    path = write_pdf(tmp_path / "oversize.pdf", mixed, "Later native page")
    monkeypatch.setattr(pdf, limit, 1)
    monkeypatch.setattr(pdf, "_get_ocr_engine", forbid_ocr)
    monkeypatch.setattr(pypdfium2, "PdfDocument", forbid_ocr)
    docs = load(path)
    assert "Native footer" in docs[0].page_content and docs[1].page_content == "Later native page"
    assert docs[1].metadata["page"] == 1 and docs[1].metadata["total_pages"] == 2
    assert docs[0].metadata["extraction_issue"] == "document_limit"
    assert docs[1].metadata["partial_pages"] == "1"
    with pytest.raises(ValueError, match="200 paginas|milhoes"):
        pdf.read_pdf_document(path)


def test_long_pdf_metadata_is_bounded_even_on_surviving_native_page(tmp_path, monkeypatch):
    import pypdfium2
    path = write_pdf(tmp_path / "202-pages.pdf", *([scan] * 201), "Still readable")
    monkeypatch.setattr(pypdfium2, "PdfDocument", forbid_ocr)
    docs = load(path)
    assert len(docs) == 202 and docs[-1].page_content == "Still readable"
    assert docs[-1].metadata["page"] == 201 and docs[-1].metadata["total_pages"] == 202
    assert docs[-1].metadata["partial_pages"].split(",") == [str(i) for i in range(1, 201)]
    assert docs[-1].metadata["partial_page_count"] == 201


def test_ocr_page_budget_and_encryption(tmp_path, monkeypatch):
    path = write_pdf(tmp_path / "budget.pdf", scan, "Middle", scan, "Last")
    engine = Mock(side_effect=lambda a: ([hit(a, "Scan one")], None))
    factory = Mock(return_value=engine)
    monkeypatch.setattr(pdf, "_get_ocr_engine", factory)
    monkeypatch.setattr(pdf, "MAX_OCR_PAGES", 1)
    with pytest.raises(ValueError, match="30 paginas"):
        pdf.read_pdf_document(path)
    factory.assert_not_called()
    docs = load(path)
    assert [d.page_content for d in docs] == ["Scan one", "Middle", "", "Last"]
    assert all(d.metadata["partial_pages"] == "3" for d in docs)
    assert docs[2].metadata["extraction_issue"] == "ocr_limit"
    assert engine.call_count == 1
    protected = PdfWriter(clone_from=path)
    protected.encrypt("password")
    protected.write(tmp_path / "protected.pdf")
    with pytest.raises(ValueError, match="senha"):
        load(tmp_path / "protected.pdf")


def test_large_embedded_raster_is_not_decoded(tmp_path, monkeypatch):
    import pypdfium2
    path = write_pdf(tmp_path / "large-image.pdf", mixed, "Final")
    monkeypatch.setattr(pypdfium2.PdfImage, "get_px_size", lambda _: (16000, 16000))
    monkeypatch.setattr(pypdfium2.PdfPage, "render", forbid_ocr)
    monkeypatch.setattr(pdf, "_get_ocr_engine", forbid_ocr)
    docs = load(path)
    assert docs[0].metadata["extraction_issue"] == "page_limit" and "Native footer" in docs[0].page_content
    assert docs[1].page_content == "Final" and docs[1].metadata["partial_pages"] == "1"
    with pytest.raises(ValueError, match="limites seguros"):
        pdf.read_pdf_document(path)


@pytest.mark.parametrize("strict", [False, True])
def test_parallel_documents_have_one_raster_and_no_inference_render_lock(tmp_path, monkeypatch, strict):
    monkeypatch.setattr(pdf, "_STRICT_CACHE", PdfReadCache())
    paths = []
    for i in range(4):
        def color(doc, n=i):
            doc.image(Image.new("RGB", (20, 20), (20 + n, 0, 0)), x=0, y=0, w=300, h=400)
        paths.append(write_pdf(tmp_path / f"{i}.pdf", color))
    started, resume = threading.Event(), threading.Event()
    gate, active, peak, refs = threading.Lock(), 0, 0, []
    def engine(a):
        nonlocal active, peak
        with gate:
            active += 1
            peak = max(peak, active)
            refs.append(weakref.ref(a))
        started.set()
        assert resume.wait(5)
        time.sleep(0.01)
        with gate:
            active -= 1
        return [hit(a, str(a[10, 10, 0]))], None
    monkeypatch.setattr(pdf, "_get_ocr_engine", lambda: engine)
    with ThreadPoolExecutor(4) as pool:
        futures = [pool.submit(pdf.read_pdf_document, p, strict=strict) for p in paths]
        try:
            assert started.wait(5)
            assert pdf.PDF_RENDER_LOCK.acquire(timeout=1), "Independent PDF renders blocked on inference"
            pdf.PDF_RENDER_LOCK.release()
        finally:
            resume.set()
        assert [f.result()["pages"][0]["text"] for f in futures] == list(map(str, range(20, 24)))
    gc.collect()
    assert peak == 1 and all(ref() is None for ref in refs)
    if strict:
        assert [pdf.read_pdf_document(p)["pages"][0]["text"] for p in paths] == list(map(str, range(20, 24)))
        assert len(refs) == 4


def test_strict_cache_is_bound_to_authorized_original_and_expires(tmp_path, monkeypatch):
    clock = [0]
    cache = PdfReadCache(entries=2, ttl=3, clock=lambda: clock[0])
    monkeypatch.setattr(pdf, "_STRICT_CACHE", cache)
    count = 0
    def engine(a):
        nonlocal count
        count += 1
        return [hit(a, f"Confidential-{count}")], None
    monkeypatch.setattr(pdf, "_get_ocr_engine", lambda: engine)
    a = write_pdf(tmp_path / "user-A.pdf", scan, "Alice")
    b = tmp_path / "user-B.pdf"
    b.write_bytes(a.read_bytes())
    result = pdf.read_pdf_document(a)
    result["pages"][0]["text"] = "Mutated"
    assert pdf.read_pdf_document(a)["pages"][0]["text"] == "Confidential-1"
    assert pdf.read_pdf_document(b)["pages"][0]["text"] == "Confidential-2"
    assert b"Confidential" not in repr(cache._items).encode() and str(a) not in repr(cache._items)
    stat = a.stat()
    raw = a.read_bytes()
    assert b"Alice" in raw
    a.write_bytes(raw.replace(b"Alice", b"Carol"))
    os.utime(a, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert a.stat().st_size == stat.st_size and a.stat().st_mtime_ns == stat.st_mtime_ns
    assert pdf.read_pdf_document(a)["pages"][1]["text"] == "Carol"
    assert count == 3
    clock[0] += 4
    assert pdf.read_pdf_document(a)["pages"][0]["text"] == "Confidential-4"
    a.unlink()
    with pytest.raises(FileNotFoundError):
        pdf.read_pdf_document(a)
    assert not cache._items
    assert list(tmp_path.iterdir()) == [b]


def test_cache_eviction_size_and_delete_during_read(tmp_path, monkeypatch):
    a = write_pdf(tmp_path / "a.pdf", scan)
    b = write_pdf(tmp_path / "b.pdf", scan)
    engine = Mock(side_effect=lambda img: ([hit(img, "Parsed")], None))
    monkeypatch.setattr(pdf, "_get_ocr_engine", lambda: engine)
    monkeypatch.setattr(pdf, "_STRICT_CACHE", PdfReadCache(entries=1))
    for path in (a, b, a, a):
        assert pdf.read_pdf_document(path)["pages"][0]["text"] == "Parsed"
    assert engine.call_count == 3
    monkeypatch.setattr(pdf, "_STRICT_CACHE", PdfReadCache(max_bytes=20))
    for _ in range(2):
        pdf.read_pdf_document(a)
    assert engine.call_count == 5 and not pdf._STRICT_CACHE._items
    monkeypatch.setattr(pdf, "_STRICT_CACHE", PdfReadCache())
    def delete_during_ocr(img):
        a.unlink()
        return [hit(img, "From bounded snapshot")], None
    engine.side_effect = delete_during_ocr
    assert pdf.read_pdf_document(a)["pages"][0]["text"] == "From bounded snapshot"
    assert not pdf._STRICT_CACHE._items


def test_prior_positioned_pdf_repair_keeps_stored_ocr(tmp_path, monkeypatch):
    words = [f"word{i}" for i in range(48)]
    def columns(doc):
        for i, word in enumerate(words):
            doc.text(10 + i % 4 * 71, 20 + i // 4 * 25, word)
    path = write_pdf(tmp_path / "positioned.pdf", columns)
    fragmented = "\n".join(words)
    repaired = repair_pdf_content(str(path), fragmented)
    assert repaired != fragmented and repaired.split() == words
    previous = fragmented + "\nScannedValue"
    assert repair_pdf_content(str(path), previous) == previous
    monkeypatch.setattr(pdf, "_get_ocr_engine", forbid_ocr)
    # Exercise a plain extraction with the historic one-word-per-line defect.
    from pypdf import PageObject
    extract = PageObject.extract_text
    def fragmented_plain(self, *args, **kwargs):
        return extract(self, *args, **kwargs) if kwargs.get("extraction_mode") == "layout" else fragmented
    monkeypatch.setattr(PageObject, "extract_text", fragmented_plain)
    for mode in ("page", "single"):
        assert load(path, mode)[0].page_content == repaired


def test_prior_short_pages_repaired_in_single_mode(tmp_path, monkeypatch):
    from pypdf import PageObject
    words = [f"line{i}" for i in range(24)]
    def digital(doc):
        for i in range(0, 24, 2):
            doc.text(18, 24 + i * 10, " ".join(words[i:i + 2]))
    path = write_pdf(tmp_path / "short-pages.pdf", digital, digital)
    extract = PageObject.extract_text
    def fragmented(self, *args, **kwargs):
        if kwargs.get("extraction_mode") == "layout":
            return extract(self, *args, **kwargs)
        return "\n".join(words)
    monkeypatch.setattr(PageObject, "extract_text", fragmented)
    doc = load(path, "single")[0]
    assert doc.page_content.count("line0 line1") == 2 and "\f" in doc.page_content


def test_offline_cpu_scan_and_mixed(tmp_path):
    pytest.importorskip("rapidocr_onnxruntime")
    image = Image.new("RGB", (840, 420), "white")
    draw = ImageDraw.Draw(image)
    draw.text((45, 140), "INVOICE TOTAL 12345", font=ImageFont.load_default(size=55), fill="black")
    def image_only(doc):
        doc.image(image, x=12, y=100, w=276, h=138)
    def with_footer(doc):
        image_only(doc)
        doc.text(18, 380, "Original footer")
    path = write_pdf(tmp_path / "real.pdf", image_only, with_footer)
    result = pdf.read_pdf_document(path, strict=False)
    assert result["ocr_pages"] == [1, 2] and result["partial_pages"] == []
    assert all("12345" in p["text"] for p in result["pages"])
    assert result["pages"][1]["text"].count("Original footer") == 1
