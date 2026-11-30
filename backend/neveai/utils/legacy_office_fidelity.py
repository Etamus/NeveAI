"""Proof obligations for the simple, text-only legacy conversion profile."""

import io
import math
import struct
from zipfile import ZipFile

from lxml import etree

from neveai.utils.document_edits import DocumentEditError, _xml


def require(test):
    if not test:
        raise DocumentEditError("A fidelidade da conversao nao foi confirmada; nenhuma copia foi entregue.")


def word97_body(storage):
    """Resolve active Word 97 main-story pieces, never scan deleted text/slack."""
    word = storage.openstream("WordDocument").read()
    require(len(word) >= 426 and word[:4] == b"\xec\xa5\xc1\x00")
    flags, = struct.unpack_from("<H", word, 10)
    require(not flags & 0x8103 and struct.unpack_from("<H", word, 152)[0] >= 34)
    main, *stories = struct.unpack_from("<8I", word, 76)
    require(0 < main < 4_000_000 and not any(stories))
    # Fields, comments and bookmarks need a richer preservation profile.
    require(not any(struct.unpack_from("<I", word, 158 + 8*i)[0] for i in (4, 5, 16, 17, 18, 19, 20, 21, 22, 23)))
    table = storage.openstream("1Table" if flags & 0x200 else "0Table").read()
    offset, length = struct.unpack_from("<II", word, 154 + 8*33)
    clx = table[offset:offset+length]
    require(len(clx) == length and len(clx) >= 21 and clx[0] == 2)
    length, = struct.unpack_from("<I", clx, 1)
    require(length == len(clx)-5 and length % 12 == 4)
    pieces = (length-4)//12
    require(0 < pieces <= 20000)
    positions = struct.unpack_from(f"<{pieces+1}I", clx, 5)
    require(positions[0] == 0 and positions[-1] == main)
    chunks = []
    for i in range(pieces):
        count = positions[i+1]-positions[i]
        location, = struct.unpack_from("<I", clx, 5+4*(pieces+1)+8*i+2)
        compressed = bool(location & 0x40000000)
        start = (location & 0x3fffffff) // (2 if compressed else 1)
        size = count * (1 if compressed else 2)
        require(count > 0 and not location & 0x80000000 and start+size <= len(word))
        chunks.append(word[start:start+size].decode("cp1252" if compressed else "utf-16-le"))
    text = "".join(chunks)
    require(text.endswith("\r") and all(c >= " " or c == "\r" for c in text))
    return text[:-1].split("\r")


def validate_biff(raw):
    # Passive BIFF8 bookkeeping, formatting, rows and scalar cells only. In particular
    # no formula, NAME, macro sheet, drawing, external reference, query, or hyperlink.
    from xlrd.biffh import biff_rec_name_dict

    allowed = set("""BOF INTERFACEHDR MMS INTERFACEEND WRITEACCESS CODEPAGE DSF XL9FILE TABID
        FNGROUPCOUNT WINDOWPROTECT PROTECT PASSWORD PROTECTIONREV4 PASSWORDREV4 WINDOW1 BACKUP
        HIDEOBJ DATEMODE PRECISION REFRESHALL BOOKBOOL FONT FORMAT XF STYLE USESELFS BOUNDSHEET
        COUNTRY RECALCID SST EXTSST EOF INDEX_B3+ CALCMODE CALCCOUNT REFMODE ITERATION DELTA
        SAVERECALC PRINTHEADERS PRINTGRIDLINES GRIDSET GUTS DEFAULTROWHEIGHT WSBOOL HEADER FOOTER
        HCENTER VCENTER SETUP DEFCOLWIDTH DIMENSIONS ROW LABELSST NUMBER RK MULRK DBCELL WINDOW2
        SELECTION PHONETIC BLANK MULBLANK BOOLERR""".split())
    i = 0
    while i < len(raw):
        if raw[i:i+4] == b"\0"*4 or i + 4 > len(raw):
            require(not any(raw[i:]))
            break
        kind, n = struct.unpack_from("<HH", raw, i)
        i += 4
        require(i + n <= len(raw) and biff_rec_name_dict.get(kind) in allowed)
        if kind == 0x85:  # BOUNDSHEET: visible, normal worksheet
            require(n >= 8 and raw[i+4:i+6] == b"\0\0")
        if kind == 0x809:
            require(n >= 4 and struct.unpack_from("<HH", raw, i) in {(0x600, 5), (0x600, 0x10)})
        if kind in (0x12, 0x13, 0x19, 0x1af, 0x1bc):
            require(not any(raw[i:i+n]))
        i += n


def sheet_inventory(data, converted):
    import xlrd
    from openpyxl import load_workbook
    from openpyxl.utils.datetime import CALENDAR_MAC_1904

    old = xlrd.open_workbook(file_contents=data, formatting_info=True, ragged_rows=True)
    new = load_workbook(io.BytesIO(converted))
    try:
        require(old.sheet_names() == new.sheetnames and bool(old.datemode) == (new.epoch == CALENDAR_MAC_1904))
        for sh, ws in zip(old.sheets(), new):
            require(not sh.visibility and ws.sheet_state == "visible" and not sh.merged_cells
                    and not ws.merged_cells.ranges and not sh.hyperlink_list and not sh.cell_note_map)
            nonempty = {}
            for r in range(sh.nrows):
                for c, cell in enumerate(sh.row(r)):
                    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        continue
                    require(cell.ctype in (xlrd.XL_CELL_TEXT, xlrd.XL_CELL_NUMBER, xlrd.XL_CELL_BOOLEAN))
                    target = ws.cell(r+1, c+1)
                    xf = old.xf_list[sh.cell_xf_index(r, c)]
                    font = old.font_list[xf.font_index]
                    require(target.number_format == old.format_map[xf.format_key].format_str
                            and (target.font.name, target.font.sz, bool(target.font.b), bool(target.font.i))
                            == (font.name, font.height / 20, bool(font.bold), bool(font.italic)))
                    nonempty[r+1, c+1] = (cell.value, {1:"s", 2:"n", 4:"b"}[cell.ctype])
            require(nonempty == {pos: (c.value, c.data_type) for pos, c in ws._cells.items() if c.value is not None})
    finally:
        old.release_resources()
        new.close()


def _tag(node):
    return etree.QName(node).localname


def _attr(node, key):
    return node.get(next((a for a in node.attrib if a.endswith("}" + key)), key))


def _odf_body(path, fmt):
    with ZipFile(path) as archive:
        require(archive.getinfo("content.xml").file_size <= 32 * 1024 * 1024)
        body = _xml(archive.read("content.xml")).find("{*}body")
    allowed = {"doc": "text sequence-decls sequence-decl p span s tab line-break forms",
               "ppt": "presentation page frame text-box p span s tab line-break list list-item list-header notes page-thumbnail settings",
               "xls": "spreadsheet calculation-settings table forms table-column table-row table-cell p span s named-expressions"}
    require(body is not None and all(_tag(n) in {"body", *allowed[fmt].split()} for n in body.iter()))
    for n in body.iter():
        require(not any(a.endswith(("}href", "}formula", "}protect", "}visibility")) for a in n.attrib))
        if _tag(n) == "forms":
            require(not len(n))
    if fmt == "doc":
        for n in body.findall(".//{*}forms"):
            n.getparent().remove(n)
        return (etree.tostring(body, method="c14n", exclusive=True), [])
    if fmt == "xls":
        return ([], [])  # The independent BIFF/OOXML inventory covers every sheet and populated cell.
    structure, geometry = [], []
    for page in body.findall(".//{*}page"):
        structure.append(("slide", _attr(page, "name"), _attr(page, "presentation-page-layout-name")))
        for frame in page.iter():
            if _tag(frame) not in ("frame", "page-thumbnail"):
                continue
            structure.append((_tag(frame), _attr(frame, "class"), _attr(frame, "layer"),
                              _attr(frame, "page-number"), _tag(frame.getparent())))
            for key in ("x", "y", "width", "height"):
                val = _attr(frame, key)
                require(val and val.endswith("cm"))
                geometry.append(float(val[:-2]))
            for p in frame.findall(".//{*}p"):
                # Span boundaries are serializer details; repeated spaces are content.
                for space in p.findall(".//{*}s"):
                    count = int(_attr(space, "c") or 1)
                    require(0 < count <= 65535)
                    space.text = " " * count
                structure.append(("paragraph", "".join(p.itertext()),
                                  sum(_tag(a) == "list-item" for a in p.iterancestors())))
    return structure, geometry


def _compare_render(before, after):
    import pymupdf

    with pymupdf.open(before) as left, pymupdf.open(after) as right:
        require(0 < len(left) == len(right) <= 100)
        for a, b in zip(left, right):
            require(a.rect == b.rect and a.rect.get_area() < 2_000_000)
            require(not a.get_image_info() and not b.get_image_info() and a.get_drawings() == b.get_drawings())
            def glyphs(page):
                for block in page.get_text("rawdict", flags=0)["blocks"]:
                    for line in block["lines"]:
                        for span in line["spans"]:
                            for char in span["chars"]:
                                yield ((line["dir"], span["font"], span["size"], span["color"], span["flags"],
                                        span["alpha"], char["c"]), char["bbox"])
            aa, bb = list(glyphs(a)), list(glyphs(b))
            require(len(aa) == len(bb))
            for (s, box), (t, other) in zip(aa, bb):
                require(s == t and all(abs(x-y) <= 1.0 for x, y in zip(box, other)))
            # Only glyph placement may differ (Office metric quantization). All
            # non-text paint operations must match, including backgrounds.
            require(all(kind in {"fill-text", "fill-path", "stroke-path"} for kind, _ in a.get_bboxlog() + b.get_bboxlog()))


def compare_conversion(directory, fmt, data, snapshot):
    first, a = _odf_body(directory / "before.odf", fmt)
    second, b = _odf_body(directory / "after.odf", fmt)
    if first != second:
        raise DocumentEditError("A conversao alterou nomes, texto ou estrutura do documento; nenhuma copia foi entregue.")
    require(len(a) == len(b) and all(math.isclose(x, y, abs_tol=0.002) for x,y in zip(a,b)))
    if fmt == "xls":
        sheet_inventory(data, snapshot.data)
    if fmt == "doc":
        import olefile
        with olefile.OleFileIO(io.BytesIO(data)) as storage:
            require(word97_body(storage) == [e["text"] for e in snapshot.elements])
    _compare_render(directory / "before.pdf", directory / "after.pdf")


def compare_edited_pages(before, after, changes):
    import pymupdf

    flat = lambda text: " ".join(text.split())
    with pymupdf.open(before) as left, pymupdf.open(after) as right:
        require(0 < len(left) == len(right) <= 100)
        pages = [flat(p.get_text()) for p in left]
        spans = [[] for _ in pages]
        for change in changes:
            old, new = flat(change["old_text"]), flat(change["new_text"])
            require(old and sum(p.count(old) for p in pages) == 1)
            i = next(i for i, text in enumerate(pages) if old in text)
            start = pages[i].index(old)
            spans[i].append((start, start+len(old), new))
        for i, (a, b) in enumerate(zip(left, right)):
            require(a.rect == b.rect and a.get_drawings() == b.get_drawings() and not b.get_image_info())
            expected = pages[i]
            previous = len(expected)
            for start, end, new in sorted(spans[i], reverse=True):
                require(end <= previous)
                expected = expected[:start] + new + expected[end:]
                previous = start
            require(flat(expected) == flat(b.get_text()))
            if not spans[i]:
                require(a.get_pixmap().samples == b.get_pixmap().samples)


def compare_edited_slides(source_odf, edited_odf, changes):
    # Slide names are independent of placeholder text, even for an explicit title edit.
    source, geometry = _odf_body(source_odf, "ppt")
    result, edited_geometry = _odf_body(edited_odf, "ppt")
    expected = list(source)
    used = set()
    for edit in changes:
        matches = [i for i, entry in enumerate(source) if entry[:2] == ("paragraph", edit["old_text"])]
        require(len(matches) == 1 and matches[0] not in used)
        i = matches[0]
        used.add(i)
        expected[i] = ("paragraph", edit["new_text"], *source[i][2:])
    require(result == expected and len(geometry) == len(edited_geometry)
            and all(math.isclose(x, y, abs_tol=0.002) for x,y in zip(geometry, edited_geometry)))
