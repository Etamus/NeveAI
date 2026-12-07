import subprocess
import sys
import time
import unittest
from importlib.util import find_spec
from unittest.mock import patch
from xml.etree import ElementTree as ET

from neveai.retrieval import pdf_tables as tables


def _fixture():
    from fpdf import FPDF

    doc = FPDF()
    doc.set_font("Helvetica", size=10)
    doc.add_page()
    with doc.table(first_row_as_headings=False) as simple:
        simple.row(("Item", "Quantity"))
        simple.row(("Decoy", "123"))
    for borders in ("ALL", "NONE"):
        doc.add_page()
        with doc.table(first_row_as_headings=False, line_height=8, borders_layout=borders) as grid:
            header = grid.row()
            header.cell("C\xf3d.", rowspan=2)
            header.cell("2024", colspan=2)
            header.cell("2025", colspan=2)
            grid.row(("Meta", "Real", "Meta", "Real"))
            grid.row(("0017", "R$ 1.234,50", "(R$ 0,75)", "", "9,00%"))
            grid.row(("A&B <X>", "R$ 0,00", "14,05%", "R$ 9.876,54", "(3,00%)"))
    return bytes(doc.output())


def _read(pdf, page=2):
    return tables.extract_complex_table_html(pdf, page_number=page, enabled=True)


class OptInGuards(unittest.TestCase):
    def test_declines_before_starting_a_worker(self):
        pdf = b"%PDF-1.7"
        with patch.object(subprocess, "Popen") as launch:
            self.assertIsNone(tables.extract_complex_table_html(pdf, page_number=1))
            self.assertIsNone(tables.extract_complex_table_html(pdf, page_number=1, enabled="false"))
            for source in ("https://example.invalid/doc.pdf", r"\\host\doc.pdf", b"bad",
                           pdf + b"x" * tables.MAX_PDF_BYTES):
                self.assertIsNone(_read(source))
            for number in (0, -1, True, "2", tables._MAX_PAGES + 1):
                self.assertIsNone(_read(pdf, number))
            with tables._WORKER:
                self.assertIsNone(_read(pdf))
            with patch.object(sys, "platform", "darwin"):
                self.assertIsNone(_read(pdf))
            launch.assert_not_called()


@unittest.skipUnless(
    sys.platform == "win32" and all(find_spec(name) for name in ("pymupdf", "win32job", "fpdf")),
    "requires the Windows opt-in profile and the backend fixture writer",
)
class OptInWorker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pdf = _fixture()

    def test_exact_header_and_value_associations_offline(self):
        # Install an audit guard in the actual worker, before the parser is imported.
        guard = """
import os, runpy, sys
def offline(event, args):
    if event.startswith("socket.") or event == "subprocess.Popen":
        os._exit(91)
    if event == "open" and not isinstance(args[0], int) and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
        os._exit(92)
    if event == "import" and args[0] == "pymupdf":
        import win32job
        limits = win32job.QueryInformationJobObject(None, win32job.JobObjectExtendedLimitInformation)
        if limits["ProcessMemoryLimit"] != 256 * 1024 * 1024:
            os._exit(93)
sys.addaudithook(offline)
runpy.run_path(sys.argv.pop(1), run_name="__main__")
"""
        popen = subprocess.Popen

        def offline_run(argv, **kwargs):
            return popen([*argv[:-2], "-c", guard, *argv[-2:]], **kwargs)

        with patch.object(subprocess, "Popen", offline_run):
            html = _read(self.pdf)
        self.assertIsNotNone(html)
        self.assertIn("A&amp;B &lt;X&gt;", html)
        header, labels, first, second = ET.fromstring(html).findall("tr")
        self.assertEqual([(c.text, c.attrib) for c in header], [
            ("C\xf3d.", {"rowspan": "2"}), ("2024", {"colspan": "2"}), ("2025", {"colspan": "2"}),
        ])
        self.assertEqual([c.text for c in labels], ["Meta", "Real", "Meta", "Real"])
        self.assertEqual([c.text or "" for c in first], ["0017", "R$ 1.234,50", "(R$ 0,75)", "", "9,00%"])
        self.assertEqual([c.text for c in second], ["A&B <X>", "R$ 0,00", "14,05%", "R$ 9.876,54", "(3,00%)"])
        self.assertNotIn("Decoy", html)

    def test_simple_borderless_and_missing_pages_decline(self):
        for page in (1, 3, 4):
            with self.subTest(page=page):
                self.assertIsNone(_read(self.pdf, page))
        self.assertIsNone(_read(b"%PDF-not a document"))

    def test_ruled_body_span_with_out_of_order_text(self):
        import pymupdf

        with pymupdf.open() as doc:
            page = doc.new_page()
            for y in (42, 62, 82, 102):
                page.draw_line((140 if y == 82 else 40, y), (240, y))
            for x in (40, 140, 240):
                page.draw_line((x, 42), (x, 102))
            for x, y, value in (
                (146, 96, "(0,20)"), (46, 86, "0031"), (146, 76, "15,20"),
                (146, 56, "Saldo"), (46, 56, "SKU"),
            ):
                page.insert_text((x, y), value, fontsize=8)
            self.assertEqual(_read(doc.tobytes(), 1), (
                '<table><tr><td>SKU</td><td>Saldo</td></tr>'
                '<tr><td rowspan="2">0031</td><td>15,20</td></tr>'
                '<tr><td>(0,20)</td></tr></table>'
            ))

    def test_geometry_and_image_ambiguity_decline(self):
        import pymupdf

        for case in ("crossing", "overlaid_image", "rotated"):
            with self.subTest(case=case), pymupdf.open(stream=self.pdf, filetype="pdf") as doc:
                page = doc[1]
                if case == "crossing":
                    page.insert_text((237, 90), "88,50", fontsize=10)  # Crosses x=244.
                elif case == "overlaid_image":
                    pixel = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 1, 1), False)
                    pixel.clear_with(255)
                    page.insert_image((200, 78, 220, 89), pixmap=pixel)
                else:
                    page.set_rotation(90)
                self.assertIsNone(_read(doc.tobytes()))

    def test_ragged_corner_is_not_an_empty_cell(self):
        import pymupdf

        with pymupdf.open() as doc:
            page = doc.new_page()
            for x, y, width, text in (
                (30, 30, 100, "Group"), (130, 30, 50, "Other"),
                (30, 50, 50, "A"), (80, 50, 50, "B"), (130, 50, 50, "C"),
                (30, 70, 50, "01"), (80, 70, 50, "89"),  # Bottom-right box does not exist.
            ):
                page.draw_rect((x, y, x + width, y + 20))
                page.insert_text((x + 4, y + 14), text, fontsize=9)
            self.assertIsNone(_read(doc.tobytes(), 1))

    def test_scan_declines_without_ocr(self):
        import pymupdf

        with pymupdf.open(stream=self.pdf, filetype="pdf") as src, pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_image(page.rect, pixmap=src[1].get_pixmap(matrix=pymupdf.Matrix(0.6, 0.6)))
            self.assertIsNone(_read(doc.tobytes(deflate=True), 1))

    def test_document_limits_and_encryption_decline(self):
        import pymupdf

        with pymupdf.open(stream=self.pdf, filetype="pdf") as doc:
            encrypted = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="reader")
            self.assertIsNone(_read(encrypted))
            for _ in range(tables._MAX_PAGES + 1 - len(doc)):
                doc.new_page()
            self.assertIsNone(_read(doc.tobytes()))

    def test_missing_profile_and_timeout_leave_the_slot_reusable(self):
        popen = subprocess.Popen
        with patch.object(subprocess, "Popen", lambda cmd, **kw: popen([cmd[0], "-S", *cmd[1:]], **kw)):
            self.assertIsNone(_read(self.pdf))

        def stalled(cmd, **kwargs):
            return popen([cmd[0], "-I", "-c", "import time; time.sleep(5)"], **kwargs)

        start = time.monotonic()
        with patch.object(tables, "_SECONDS", 0.2), patch.object(subprocess, "Popen", stalled):
            self.assertIsNone(_read(self.pdf + b" " * (256 * 1024)))
        self.assertLess(time.monotonic() - start, 3)  # The child never drained the input pipe.
        self.assertIsNotNone(_read(self.pdf))


if __name__ == "__main__":
    unittest.main()
