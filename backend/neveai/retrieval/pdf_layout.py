"""Recover PDF text whose positioned words were extracted as separate lines."""

from collections import Counter
from pathlib import Path

from neveai.utils.generated_files import MAX_SOURCE_CHARS


def pdf_line_counts(text):
    lines = single = 0
    for line in text.splitlines():
        words = line.split(None, 1)
        if words:
            lines += 1
            single += len(words) == 1
    return lines, single


def has_fragmented_pdf_text(text: str) -> bool:
    lines, single = pdf_line_counts(text)
    return lines >= 40 and single > 0.85 * lines


def preserves_words(original, layout):
    return bool(layout) and not (Counter(original.split()) - Counter(layout.split()))


def read_pdf_layout(path: str) -> str:
    from pypdf import PdfReader

    source = Path(path)
    if source.stat().st_size > 20 * 1024 * 1024:
        return ""
    with source.open("rb") as stream, PdfReader(stream) as reader:
        if reader.is_encrypted or len(reader.pages) > 200:
            return ""
        texts, size = [], 0
        for page in reader.pages:
            text = (page.extract_text(extraction_mode="layout") or "").strip()
            size += len(text) + 2
            if size > MAX_SOURCE_CHARS:
                return ""
            texts.append(text)
    return "\n\n".join(texts)


def repair_pdf_content(path: str, text: str) -> str:
    if len(text) > MAX_SOURCE_CHARS or not has_fragmented_pdf_text(text):
        return text
    try:
        layout = read_pdf_layout(path)
        # A metadata read must not invoke OCR or erase previously indexed scan text.
        if preserves_words(text, layout):
            return layout
    except Exception:
        pass
    return text
