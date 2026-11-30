import asyncio
from unittest.mock import AsyncMock

from openpyxl import Workbook


def test_short_list_heading_does_not_swallow_the_second_replacement():
    from neveai.utils.document_edit_planner import parse_quoted_replacement, propose_document_edits
    from neveai.utils.document_edits import apply_document_edits, inspect_document

    prompt = 'Substitua no arquivo:\n- "Ana" por "Lia"\n- "Lia" por "Eva"'
    assert parse_quoted_replacement(prompt) is None
    snap = inspect_document(b"Ana Lia\r\nInalterado", "txt")
    complete = AsyncMock(side_effect=AssertionError("Literal list was sent for a rewrite"))
    changes = asyncio.run(propose_document_edits(snap, prompt, complete))
    assert apply_document_edits(snap, changes)[0] == b"Lia Eva\r\nInalterado"


def test_one_row_workbook_is_read_and_closed_immediately(tmp_path):
    from neveai.retrieval.loaders.main import FastSpreadsheetLoader

    path = tmp_path / "single.xlsx"
    wb = Workbook()
    wb.active.append(["Unica linha"])
    wb.save(path)
    wb.close()
    docs = FastSpreadsheetLoader(str(path)).load()
    assert [doc.page_content for doc in docs] == ["Unica linha"]
    path.unlink()  # Windows rejects deletion if pandas still owns the open handle.


def test_pdf_literal_list_preserves_coordinates_and_reading_order():
    import pymupdf
    from neveai.utils.document_edit_planner import propose_document_edits
    from neveai.utils.document_edits import apply_document_edits, inspect_document

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((70, 90), "Red Sun", fontname="Helvetica")
        origins = [word[:2] for word in page.get_text("words")]
        snap = inspect_document(doc.tobytes(), "pdf")
    prompt = 'Replace the following texts:\n"Sun" with "Sky"\n"Red" with "Tan"'
    edits = asyncio.run(propose_document_edits(snap, prompt, AsyncMock(side_effect=AssertionError)))
    with pymupdf.open(stream=apply_document_edits(snap, edits)[0], filetype="pdf") as doc:
        words = doc[0].get_text("words")
        assert [word[4] for word in words] == ["Tan", "Sky"]
        assert all(abs(a - b) < 0.1 for w, origin in zip(words, origins) for a, b in zip(w[:2], origin))
