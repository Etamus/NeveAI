"""Native-first local PDF extraction, with bounded OCR and sealed strict-read caching."""

from contextlib import closing
from io import BytesIO
from math import isfinite
from os import fstat
from pathlib import Path
from threading import Lock, RLock

from neveai.retrieval.pdf_layout import pdf_line_counts, preserves_words
from neveai.utils.generated_files import GeneratedFileError, MAX_SOURCE_CHARS
from neveai.utils.pdf_ocr_layout import PageLimitError, image_body, merge_blocks, ocr_blocks
from neveai.utils.pdf_read_cache import PdfReadCache

PDF_RENDER_LOCK = RLock()  # Also used by the PDF edit and web readers.
_RASTER_SLOT = Lock()
_STRICT_CACHE = PdfReadCache()
MAX_PDF_BYTES = 32 * 1024 * 1024
MAX_PAGES = 200
MAX_OCR_PAGES = 30
MIN_CONFIDENCE = 0.6

_ISSUES = {
    "native_failed": "Nao foi possivel extrair o texto nativo da pagina {n}.",
    "ocr_unavailable": "OCR local indisponivel para ler a pagina {n}.",
    "ocr_failed": "Nao foi possivel ler a pagina digitalizada {n}; envie uma copia mais nitida.",
    "low_confidence": "OCR com baixa confianca na pagina {n}; revise a digitalizacao antes de editar.",
    "ocr_limit": "O PDF precisa de OCR em mais de 30 paginas; divida-o para processamento seguro.",
    "page_limit": "A pagina {n} excede os limites seguros de processamento de imagens.",
    "document_limit": "OCR omitido: o PDF excede os limites seguros para OCR.",
    "text_limit": "O texto do PDF excede 4 milhoes de caracteres.",
}

_LIMIT_MESSAGE = "Ferramentas aceita PDFs de ate 200 paginas e 32 MB por arquivo."
_PROVENANCE = {"source", "page", "page_label", "ocr", "ocr_pages", "ocr_confidence",
               "extraction_issue", "partial_pages", "partial_page_count", "total_pages"}


def _get_ocr_engine():
    from neveai.retrieval.ocr_runtime import get_ocr_engine

    return get_ocr_engine()


def _native_text(page):
    painted_object = False

    def visit(operator, operands, cm, tm):
        nonlocal painted_object
        if operator in (b"Do", b"INLINE IMAGE"):
            painted_object = True

    text = (page.extract_text(visitor_operand_before=visit) or "").strip()
    # An inline scan without a Resources dictionary may have no pypdf callbacks.
    return text, painted_object or (not text and "/Contents" in page)


def _layout_text(page, original):
    try:
        layout = (page.extract_text(extraction_mode="layout") or "").strip()
        if preserves_words(original, layout):
            return layout
    except Exception:
        pass  # E.g. unsupported fonts/rotation. Never lose the working native text.
    return original


def _metadata(reader):
    info = reader.metadata
    meta = {"producer": "PyPDF", "creator": "PyPDF", "creationdate": ""}
    for key, value in (info or {}).items():
        key = str(key).lstrip("/").lower()
        if key not in _PROVENANCE:
            meta[key] = str(value).strip()
    for key, attr in (("creationdate", "creation_date"), ("moddate", "modification_date")):
        try:
            date = getattr(info, attr, None)
            if date:
                meta[key] = date.isoformat()
        except (ValueError, TypeError, OverflowError):
            pass
    meta["total_pages"] = len(reader.pages)
    return meta


def _raster_inference(document, index, scale, engine):
    # Reserve under the PDFium lock, but wait outside it. An edit may already
    # own the reentrant lock: the slot holder must never need it again to finish.
    while True:
        with PDF_RENDER_LOCK:
            if _RASTER_SLOT.acquire(blocking=False):
                try:
                    with closing(document[index]) as page, closing(page.render(
                        scale=scale, rev_byteorder=True, limit_image_cache=True
                    )) as bitmap:
                        rgb = bitmap.to_numpy().copy()
                except BaseException:
                    _RASTER_SLOT.release()
                    raise
                break
        with _RASTER_SLOT:
            pass
    try:
        candidate, _ = engine(rgb)
        return candidate, rgb.shape[1], rgb.shape[0]
    finally:
        _RASTER_SLOT.release()


def _recognize(document, index, size, engine, native, regions):
    best, best_rank, issue = [], (-1, -1), "ocr_failed"
    for max_scale, max_side in ((2, 2000), (3, 3000)):
        scale = min(max_scale, max_side / max(size))
        try:
            candidate, width, height = _raster_inference(document, index, scale, engine)
            lines, accounted = ocr_blocks(candidate, width, height, native, regions)
        except (ImportError, PageLimitError):
            raise
        except Exception:
            break
        if not lines:
            if accounted and best_rank == (-1, -1):
                return [], None
            continue
        good = [line for line in lines if line["confidence"] >= MIN_CONFIDENCE]
        if len(good) == len(lines):
            return good, None
        rank = (len(good), min(line["confidence"] for line in lines))
        if rank > best_rank:
            best, best_rank, issue = good, rank, "low_confidence"
    return best, issue


def _issue(record, code, strict):
    if strict:
        raise GeneratedFileError(_ISSUES[code].format(n=record["number"]))
    record["extraction_issue"] = code


def _supplement(data, pages, candidates, remaining, strict, all_images):
    from neveai.retrieval.upload_progress import extraction_progress
    try:
        with PDF_RENDER_LOCK:
            import pypdfium2 as pdfium
            document = pdfium.PdfDocument(data)
    except Exception as exc:
        for index in candidates:
            _issue(pages[index], "ocr_unavailable" if isinstance(exc, ImportError) else "ocr_failed", strict)
        return
    try:
        plans = []
        for index in candidates:
            record = pages[index]
            try:
                with PDF_RENDER_LOCK, closing(document[index]) as page:
                    size = page.get_size()
                    if not all(isfinite(v) and v > 0 for v in size):
                        raise PageLimitError
                    body = image_body(page, record["text"], all_images)
            except Exception as exc:
                _issue(record, "page_limit" if isinstance(exc, PageLimitError) else "ocr_failed", strict)
                continue
            if body is not None:
                if len(plans) >= MAX_OCR_PAGES:
                    _issue(record, "ocr_limit", strict)
                else:
                    plans.append((index, size, *body))

        if not plans:
            return
        try:
            engine = _get_ocr_engine()
        except Exception:
            engine = None
        for pos, (index, size, regions, native) in enumerate(plans):
            extraction_progress(13 + 11 * pos // len(plans))
            record = pages[index]
            if engine is None or remaining <= 0:
                _issue(record, "ocr_unavailable" if engine is None else "text_limit", strict)
                continue
            try:
                extra, issue = _recognize(document, index, size, engine, native, regions)
            except ImportError:
                engine, extra, issue = None, [], "ocr_unavailable"
            except PageLimitError:
                extra, issue = [], "page_limit"
            if extra:
                text, blocks = merge_blocks(native, extra)
                cost = max(0, len(text) - len(record["text"]))
                if cost > remaining:
                    remaining, issue = 0, "text_limit"
                else:
                    remaining -= cost
                    record.update(text=text, blocks=blocks, bbox_space="normalized_top_left",
                                  ocr=True, ocr_confidence=min(b["confidence"] for b in extra))
            if issue:
                _issue(record, issue, strict)
    finally:
        with PDF_RENDER_LOCK:
            document.close()


def _extract(stream, data, strict, all_images):
    from neveai.retrieval.upload_progress import extraction_progress
    from pypdf import PdfReader

    pages, candidates, chars = [], [], 0
    short_pages, total_lines, single_lines = [], 0, 0
    with PdfReader(stream) as reader:
        if reader.is_encrypted:
            raise GeneratedFileError("O PDF esta protegido por senha.")
        large = data is None or len(reader.pages) > MAX_PAGES
        if large and strict:
            raise GeneratedFileError(_LIMIT_MESSAGE)
        meta = _metadata(reader)
        try:
            labels = reader.page_labels if "/PageLabels" in reader.root_object else []
        except Exception:
            labels = []
        page_count = len(reader.pages)
        for index in range(page_count):
            extraction_progress(3 + 10 * index // page_count)
            number = index + 1
            record = {"number": number, "page_label": labels[index] if index < len(labels) else str(number),
                      "text": ""}
            try:
                page = reader.pages[index]
                text, inspect_images = _native_text(page)
                if text:
                    if strict:
                        text = _layout_text(page, text)
                    else:
                        lines, single = pdf_line_counts(text)
                        total_lines += lines
                        single_lines += single
                        if single > 0.85 * lines:
                            if lines >= 40:
                                text = _layout_text(page, text)
                            elif lines > 1:
                                short_pages.append(index)
                record["text"] = text
            except Exception:
                _issue(record, "native_failed", strict)
                inspect_images = True
            if inspect_images:
                candidates.append(index)
            chars += len(record["text"])
            if strict and chars > MAX_SOURCE_CHARS:
                _issue(record, "text_limit", True)
            pages.append(record)
        # Legacy single-mode PDFs can meet the fragmentation threshold across
        # several short pages even though none independently has forty lines.
        if total_lines >= 40 and single_lines > 0.85 * total_lines:
            for index in short_pages:
                record = pages[index]
                text = _layout_text(reader.pages[index], record["text"])
                chars += len(text) - len(record["text"])
                record["text"] = text
    if candidates:
        if large or chars > MAX_SOURCE_CHARS:
            for index in candidates:
                pages[index].setdefault("extraction_issue", "document_limit")
        else:
            _supplement(data, pages, candidates, MAX_SOURCE_CHARS - chars, strict, all_images)
    return {
        "format": "pdf", "metadata": meta, "pages": pages,
        "ocr_pages": [p["number"] for p in pages if p.get("ocr")],
        "partial_pages": [p["number"] for p in pages if "extraction_issue" in p],
    }


def read_pdf_document(path: str, *, strict: bool = True, extract_images: bool = False) -> dict:
    """Tools/edits fail closed; retrieval keeps native text even beyond OCR limits."""
    source = Path(path)
    try:
        stream = source.open("rb")  # Recheck access/existence even on a potential cache hit.
    except OSError:
        _STRICT_CACHE.discard(source)
        raise
    with stream:
        stat = fstat(stream.fileno())
        data = stream.read(MAX_PDF_BYTES + 1) if stat.st_size <= MAX_PDF_BYTES else None
        if data is None or len(data) > MAX_PDF_BYTES:
            _STRICT_CACHE.discard(source)
            if strict:
                raise GeneratedFileError(_LIMIT_MESSAGE)
            stream.seek(0)
            return _extract(stream, None, False, extract_images)

    def extract():
        return _extract(BytesIO(data), data, strict, extract_images)

    return _STRICT_CACHE.read(source, stat, data, extract_images, extract) if strict else extract()
