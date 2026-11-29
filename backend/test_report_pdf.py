import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf

from neveai.utils.document_edits import inspect_document_path
from neveai.utils.generated_files import GeneratedFileError, _build_pdf
from neveai.utils.report_pdf import apply_report_edits, build_report_pdf, report_blocks, report_record


class ReportPdfTest(unittest.TestCase):
    def test_table_repeats_and_survives_page_breaks(self):
        source = "# Inventário\n| Peça | Quantidade |\n|---|---|\n" + "\n".join(
            f"| Item {i} | {i} |" for i in range(150)
        )
        with pymupdf.open(stream=build_report_pdf(source), filetype="pdf") as doc:
            self.assertGreater(len(doc), 1)
            for page in doc:
                self.assertEqual(page.get_text().count("Quantidade"), 1)
                self.assertTrue(page.get_pixmap(matrix=pymupdf.Matrix(.5, .5)).samples)
            self.assertIn("Item 149", doc[-1].get_text())

    def test_chart_and_code_are_data(self):
        source = '# Dados\n```neve-chart\n{"title":"Vendas","rows":[["Janeiro",0],["Março",3.5]]}\n```\n```typst\n#read("private")\n```'
        with pymupdf.open(stream=build_report_pdf(source), filetype="pdf") as doc:
            text = doc[0].get_text()
            self.assertIn("Vendas", text)
            self.assertIn("Março", text)
            self.assertIn("private", text)
            self.assertTrue(doc[0].get_drawings())

    def test_invalid_chart_does_not_publish_as_plain_text(self):
        for rows in ([], [["x", -1]], [["x", True]], [["x", float("nan")]], [["x", 2]] * 33):
            with self.subTest(rows=rows), self.assertRaises(GeneratedFileError):
                _build_pdf('```neve-chart\n' + json.dumps({"title": "Test", "rows": rows}) + '\n```')

    def test_edits_keep_unrelated_content_and_original(self):
        source = "# Resultado\nFrase antiga.\nDetalhe preservado."
        data = build_report_pdf(source)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "relatorio.pdf"
            path.write_bytes(data)
            record = report_record(data, source)
            snapshot = inspect_document_path(str(path), "pdf", record)
            self.assertEqual(snapshot.inventory["pdf_edit_strategy"], "report_source")
            new, report, markdown = apply_report_edits(snapshot, [
                {"id":"line2", "old_text":"Frase antiga.", "new_text":"Frase nova."}
            ])
            self.assertEqual(markdown, source.replace("antiga", "nova"))
            self.assertEqual(report["source_sha256"], record["sha256"])
            self.assertEqual(path.read_bytes(), data)
            with pymupdf.open(stream=new, filetype="pdf") as doc:
                text = doc[0].get_text()
                self.assertIn("Frase nova.", text)
                self.assertIn("Detalhe preservado.", text)
                self.assertNotIn("antiga", text)
            for candidate in (None, {**record, "sha256": "outdated"}):
                snap = inspect_document_path(str(path), "pdf", candidate)
                self.assertNotEqual(snap.inventory.get("pdf_edit_strategy"), "report_source")

    def test_plain_report_has_compatibility_path(self):
        with patch("neveai.utils.report_pdf.build_report_pdf", side_effect=ImportError):
            with pymupdf.open(stream=_build_pdf("Relatório simples"), filetype="pdf") as doc:
                self.assertIn("Relatório simples", doc[0].get_text())

    def test_planner_validates_report_lines_not_pdf_pages(self):
        from neveai.utils.document_edit_planner import propose_document_edits

        source = "Vendas de abril.\n\nDetalhes de maio."
        original = build_report_pdf(source)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.pdf"
            path.write_bytes(original)
            snapshot = inspect_document_path(str(path), "pdf", report_record(original, source))
            for prompt, expected in [('Troque "abril" por "junho"', source.replace("abril", "junho")),
                                     ("Remova o último parágrafo", "Vendas de abril.")]:
                changes = asyncio.run(propose_document_edits(snapshot, prompt, None))
                new, _, markdown = apply_report_edits(snapshot, changes)
                self.assertEqual(markdown.strip(), expected)
                self.assertNotEqual(new, original)

    def test_table_does_not_swallow_paragraphs_with_pipes(self):
        blocks = report_blocks("A | B\nOutra linha.\n- Item")
        self.assertEqual([x["kind"] for x in blocks], ["paragraph", "paragraph", "bullet"])

    def test_wide_table_repeats_label_and_retains_all_columns(self):
        cols = ["Produto"] + [f"Dado{i}" for i in range(13)]
        source = "\n".join(" | ".join(row) for row in (cols, ["---"]*14, ["Maçã"]+list(map(str, range(13)))))
        blocks = report_blocks(source)
        self.assertEqual([b["rows"][0][0] for b in blocks], ["Produto"]*3)
        self.assertEqual([v for b in blocks for v in b["rows"][0][1:]], cols[1:])
        with pymupdf.open(stream=build_report_pdf(source), filetype="pdf") as doc:
            self.assertIn("Dado12", doc[-1].get_text())


if __name__ == "__main__":
    unittest.main()
