"""Geometry for combining native PDF lines and OCR in displayed-page coordinates."""

from contextlib import closing
from difflib import SequenceMatcher
from math import isfinite
from unicodedata import normalize


class PageLimitError(ValueError):
    pass


def _box(x1, y1, x2, y2):
    if not all(map(isfinite, (x1, y1, x2, y2))):
        return None
    left, right = sorted((x1, x2))
    top, bottom = sorted((y1, y2))
    box = (max(0, left), max(0, top), min(1, right), min(1, bottom))
    return box if box[2] > box[0] and box[3] > box[1] else None


def _display_box(converter, bounds):
    # Use PDFium's render transform, including CropBox offsets and /Rotate.
    x1, y1 = converter.to_bitmap(*bounds[:2])
    x2, y2 = converter.to_bitmap(*bounds[2:])
    return _box(x1 / 10000, y1 / 10000, x2 / 10000, y2 / 10000)


def _area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def _contains_center(region, box):
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return region[0] <= x <= region[2] and region[1] <= y <= region[3]


def _native_blocks(page, text, converter):
    if len(text) > 32_000:
        raise PageLimitError
    lines = text.splitlines()
    if len(lines) > 512:
        raise PageLimitError
    blocks = [{"text": line, "source": "native"} for line in lines]
    if not blocks:
        return blocks
    starts = {}
    with closing(page.get_textpage()) as textpage:
        for block in blocks:
            needle = " ".join(block["text"].split())
            if not needle or len(needle) > 1024:
                continue
            with closing(textpage.search(needle, index=starts.get(needle, 0))) as search:
                match = search.get_next()
            if match:
                index, count = match
                starts[needle] = index + count
                first = textpage.get_charbox(index, loose=True)
                last = textpage.get_charbox(index + count - 1, loose=True)
                bounds = (min(first[0], last[0]), min(first[1], last[1]),
                          max(first[2], last[2]), max(first[3], last[3]))
                box = _display_box(converter, bounds)
                if box:
                    block["bbox"] = list(box)
    return blocks


def _searchable(region, blocks):
    # A dense text layer across the image body is common in already-OCRed PDFs.
    # Headers, footers or an isolated native paragraph do not satisfy this test.
    bands, wide_bands, chars = set(), set(), 0
    for block in blocks:
        box = block.get("bbox")
        if box and _contains_center(region, box):
            y = (box[1] + box[3]) / 2
            band = min(7, int(8 * (y - region[1]) / (region[3] - region[1])))
            bands.add(band)
            if min(region[2], box[2]) - max(region[0], box[0]) >= 0.3 * (region[2] - region[0]):
                wide_bands.add(band)
            chars += len(block["text"].strip())
    return len(bands) >= 7 and len(wide_bands) >= 4 and chars >= 240


def _substantial_image(regions):
    areas = [_area(region) for region in regions]
    return max(areas, default=0) >= 0.10 or sum(areas) >= 0.20


def image_body(page, text, all_images):
    """Inspect displayed objects, not shared XObject resources or decoded images."""
    import pypdfium2 as pdfium

    converter = pdfium.PdfPosConv(page, (0, 0, 10000, 10000, 0))
    regions, pixels = [], 0
    for index, obj in enumerate(page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])):
        if index >= 256:
            raise PageLimitError
        bounds, parent = obj.get_bounds(), obj.container
        while parent:
            bounds = parent.get_matrix().on_rect(*bounds)
            parent = parent.container
        width, height = obj.get_px_size()
        pixels += width * height
        region = _display_box(converter, bounds)
        if region:
            regions.append(region)
    if not regions:
        return None
    # Ignore small decorations by default, but allow a scan split into tiles.
    if text and not all_images and not _substantial_image(regions):
        return None
    blocks = _native_blocks(page, text, converter)
    if not all_images and text:
        regions = [r for r in regions if not _searchable(r, blocks)]
        if not _substantial_image(regions):
            return None
    if pixels > 64_000_000:
        raise PageLimitError
    return regions, blocks


def _key(text):
    return "".join(c for c in normalize("NFKC", text).casefold() if c.isalnum())


def _overlaps(a, b):
    # Text glyph and OCR boxes seldom have the same ascent/descent.
    return (min(a[2], b[2]) > max(a[0], b[0]) and
            min(a[3], b[3]) + 0.003 > max(a[1], b[1]))


def _native_echo(key, box, keys):
    if not key:
        return False
    nearby = []
    for line, other in keys:
        if box and other and not _overlaps(box, other):
            continue
        if key in line:
            return True
        if box and other and line:
            nearby.append(line)
            if (len(nearby) <= 8 and 6 <= len(key) <= 160 and abs(len(key) - len(line)) <= 2
                    and SequenceMatcher(None, key, line).ratio() >= 0.85):
                return True
    # OCR sometimes joins several adjacent native runs on a single baseline.
    return len(nearby) > 1 and key in "".join(nearby)


def ocr_blocks(candidate, width, height, native, regions):
    """Return supplemental lines and whether a native line accounted for image text."""
    keys = [(_key(b["text"]), b.get("bbox")) for b in native if b["text"].strip()]
    extras, accounted, chars = [], False, 0
    for index, (points, value, score) in enumerate(candidate if candidate is not None else ()):
        text = str(value).strip()
        chars += len(text)
        if index >= 1024 or chars > 128_000:
            raise PageLimitError
        if not text:
            continue
        box = None
        if points is not None and len(points) >= 2:
            xs, ys = zip(*points)
            box = _box(min(xs) / width, min(ys) / height, max(xs) / width, max(ys) / height)
        if native and box and not any(_contains_center(region, box) for region in regions):
            continue
        key = _key(text)
        if _native_echo(key, box, keys):
            accounted = True
            continue
        confidence = float(score)
        block = {"text": text, "source": "ocr",
                 "confidence": confidence if 0 <= confidence <= 1 else 0.0}
        if box:
            block["bbox"] = list(map(float, box))
        extras.append(block)
    return extras, accounted


def merge_blocks(native, extra):
    """Insert image lines and point geometry at spans of the single stored text."""
    def position(block):
        box = block.get("bbox")
        return ((box[1] + box[3]) / 2, box[0]) if box else (2, 0)

    inserts = [[] for _ in range(len(native) + 1)]
    anchors = [(i, position(block)) for i, block in enumerate(native) if "bbox" in block]
    for block in sorted(extra, key=position):
        at = next((i for i, point in anchors if point > position(block)), len(native))
        inserts[at].append(block)
    merged = []
    for i, block in enumerate(native):
        merged.extend(inserts[i])
        merged.append(block)
    merged.extend(inserts[-1])
    spans, offset = [], 0
    for block in merged:
        end = offset + len(block["text"])
        if end > offset:
            spans.append({"start": offset, "end": end,
                          **{k: v for k, v in block.items() if k != "text"}})
        offset = end + 1
    return "\n".join(block["text"] for block in merged), spans
