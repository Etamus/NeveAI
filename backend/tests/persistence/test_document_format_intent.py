import ast
from pathlib import Path
import re

import pytest

from neveai.utils.generated_files import MIME_TYPES, FORMAT_ALIASES


def formats():
    path = Path(__file__).parents[2] / "neveai/tools/builtin.py"
    names = {"_DOTTED_ONLY_GENERATED_FORMATS", "_PLAIN_GENERATED_FORMATS", "GENERATED_FILE_FORMAT_PATTERN",
             "_get_requested_generated_file_format", "_get_attached_generated_file_format", "_resolve_generated_file_format"}
    nodes = [node for node in ast.parse(path.read_text(encoding="utf-8")).body if
             isinstance(node, ast.FunctionDef) and node.name in names or
             isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id in names for target in node.targets)]
    scope = dict(re=re, Path=Path, MIME_TYPES=MIME_TYPES, FORMAT_ALIASES=FORMAT_ALIASES)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), scope)
    return scope


@pytest.mark.parametrize("prompt,expected", [
    ("Crie um PDF curto explicando dataclasses do Python", "pdf"),
    ("Crie um PDF sobre JavaScript", "pdf"),
    ("Crie um DOCX sobre C++", "docx"),
    ("Crie um DOCX sobre Excel", "docx"),
    ("Faca um Word sobre CSV", "docx"),
    ("Crie um CSV sobre Word", "csv"),
    ("Gere um PowerPoint sobre Python", "pptx"),
    ("Crie um arquivo Markdown sobre Python", "md"),
    ("Crie um arquivo .py que extraia dados de um PDF", "py"),
    ("Escreva um script Python que converta CSV para PDF", "py"),
    ("Python script converting CSV to PDF", "py"),
    ("Faca em Python um conversor de PDF para CSV", "py"),
    ("Crie um PDF com codigo em Python", "pdf"),
    ("Crie um PDF sobre como converter Excel para CSV", "pdf"),
    ("Converta o PDF em Word", "docx"),
    ("Converta o Word para PDF", "pdf"),
    ("Converta o PDF em um documento Word", "docx"),
    ("Converta o CSV em uma planilha Excel", "xlsx"),
    ("Converta o PDF para uma apresentação do PowerPoint", "pptx"),
    ("Convert .py to PDF", "pdf"),
    ("Convert PDF to DOCX", "docx"),
    ("Crie um arquivo .py que converta CSV em PDF", "py"),
    ("Crie um PDF comparando arquivos .js e .ts", "pdf"),
    ("Gere um arquivo .c", "c"),
    ("Gere um arquivo .h", "h"),
    ("Remova o ultimo paragrafo", ""),
    ("Crie uma planilha Excel", "xlsx"),
    ("Crie um programa JavaScript", "js"),
])
def test_output_format_not_subject_language(prompt, expected):
    assert formats()["_get_requested_generated_file_format"](prompt) == expected


def test_requested_pdf_overrides_wrong_model_filename_and_format():
    assert formats()["_resolve_generated_file_format"]("dataclasses.py", "py", {"user_prompt": "Crie um PDF sobre Python"}) == ("dataclasses.pdf", "pdf")


def test_existing_attachment_format_kept_without_new_format_request():
    assert formats()["_resolve_generated_file_format"]("edited", "docx", {"user_prompt": "Remova o ultimo paragrafo", "files": [{"name": "original.pdf"}]}) == ("edited.pdf", "pdf")


@pytest.mark.parametrize("prompt,expected", [
    ("Leia a planilha anexa e prepare um resumo em PDF.", "pdf"),
    ("Com base na planilha anexa, fa\u00e7a um relat\u00f3rio em PDF.", "pdf"),
    ("Converta o XLSB em uma planilha Excel", "xlsx"),
    ("Exporte a planilha para CSV", "csv"),
])
def test_macro_input_explicit_derivative_wins_at_publication(prompt, expected):
    md = {"user_prompt": prompt, "files": [{"name": "Inventario.xlsb"}]}
    assert formats()["_resolve_generated_file_format"]("sugestao.docx", "docx", md) == ("sugestao." + expected, expected)


def test_publication_cannot_turn_macro_request_into_docx_or_xlsx():
    from neveai.utils.document_edit_intent import EditClarification, output_destination

    resolve = formats()["_resolve_generated_file_format"]
    md = {"files": [{"name": "Inventario.xlsm"}]}
    for prompt in ("Melhore a macro por completo", "Melhore a macro em Excel", "Essa macro precisa ficar mais rapida"):
        assert not output_destination(prompt)
        with pytest.raises(EditClarification, match="Qual rotina da macro deve mudar"):
            resolve("sugestao.docx", "docx", dict(md, user_prompt=prompt))


def test_source_edit_uses_current_attachment_not_history_or_quoted_operand():
    md = {"user_prompt": 'Corrija o titulo que menciona "PDF"', "files": [{"name": "Historico.xlsb"}],
          "file_generation_inputs": [{"name": "Atual.pptx"}]}
    assert formats()["_resolve_generated_file_format"]("sugestao.docx", "docx", md) == ("sugestao.pptx", "pptx")
