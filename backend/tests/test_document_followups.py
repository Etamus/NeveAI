import ast
import asyncio
import io
from pathlib import Path
import re
from types import SimpleNamespace
from typing import Optional
from unittest.mock import AsyncMock, Mock

import pytest
import pymupdf

from neveai.utils.document_edit_planner import (
    propose_document_edits, requests_last_paragraph_removal,
)
from neveai.utils.document_edits import inspect_document, apply_document_edits


def middleware_scope():
    from test_web_search_intent import router
    scope = router()
    names = {"_route_document_turn", "_plan_attachment_file_generation", "_file_research_evidence"}
    source = Path(__file__).parents[1] / "neveai/utils/middleware.py"
    nodes = [node for node in ast.parse(source.read_text(encoding="utf-8")).body
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names]
    scope.update(Path=Path, Request=object, UserModel=object, Optional=Optional,
                 _get_file_generation_source_payloads=Mock(return_value=[{"id": "source", "name": "original.pdf"}]),
                 _build_file_generation_fallback_plan=Mock(return_value={"filename": "original.pdf"}))
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), scope)
    return scope


@pytest.mark.parametrize("reply,expected", [
    ("chat", "chat"), ("independent_chat", "independent_chat"), ("read", "read"),
    ("new_file", "new_file"), ("use_file", "use_file"),
    ("unrecognized", "chat"), (None, "chat"),
])
def test_document_router_respects_semantic_result_and_fails_closed(reply, expected):
    import json
    scope = middleware_scope()
    model = AsyncMock(return_value={"mode": reply})
    scope.update(json=json, log=Mock(), generate_chat_completion=model,
                 get_task_model_id=lambda *args: "local", get_content_from_message=lambda m: m["content"],
                 _get_json_response_content=lambda r: r, _load_model_json=lambda r: r,
                 TASKS=SimpleNamespace(FUNCTION_CALLING="route"))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(TASK_MODEL=""))))
    prompt = 'Ainda estou decidindo o que fazer.'
    body = {"model": "local", "messages": [dict(role="assistant", content="Qual rotina?"),
                                          dict(role="user", content=prompt)]}
    assert asyncio.run(scope["_route_document_turn"](request, body, None, {}, prompt,
                       [{"name":"Base.xlsb","content":"DO NOT SEND SOURCE"}])) == expected
    message = model.await_args.kwargs["form_data"]["messages"][-1]["content"]
    assert prompt in message and 'Qual rotina?' in message and "DO NOT SEND SOURCE" not in message
    model.side_effect = RuntimeError("model unavailable")
    assert asyncio.run(scope["_route_document_turn"](request, body, None, {}, prompt, [])) == "chat"


def test_localized_deletion_keeps_source_format_without_planning_rewrite():
    scope = middleware_scope()
    result = asyncio.run(scope["_plan_attachment_file_generation"](
        object(), {}, object(), {}, "Remova o ultimo paragrafo", [{}], True))
    assert result["output_format"] == "pdf"
    assert result["operation"] == "edit"
    assert result["edit_mode"] == "patch"
    assert not result["strip_source_metadata"]
    scope["generate_chat_completion"].assert_not_awaited()


@pytest.mark.parametrize("fmt", ["pdf", "docx", "pptx", "xlsx", "txt"])
def test_attachment_revision_preserves_format_and_requires_a_patch(fmt):
    scope = middleware_scope()
    scope["_get_file_generation_source_payloads"].return_value = [{"id": "source", "name": "Anexo." + fmt}]
    result = asyncio.run(scope["_plan_attachment_file_generation"](
        object(), {}, object(), {}, 'Corrija o titulo que menciona "PDF"', [{}], True))
    assert (result["operation"], result["edit_mode"], result["output_format"]) == ("edit", "patch", fmt)
    assert result["preserve_attachment_edit"]
    scope["generate_chat_completion"].assert_not_awaited()


def test_web_document_evidence_retains_passages_and_metadata_without_duplicate_container():
    from copy import deepcopy
    text = "Complete retrieved passage. " * 500
    sources = [{"source":{"type":"web_search","name":"Web search","docs":[{"content":text}],
                           "items":[{"snippet":"Unopened search result"}],"urls":["https://example.test"]},
                "document":[text],"metadata":[{"source":"https://example.test","excerpt":True}]}]
    original = deepcopy(sources)
    result = middleware_scope()["_file_research_evidence"](sources)
    assert result[0]["document"] == [text]
    assert result[0]["metadata"] == sources[0]["metadata"]
    assert "docs" not in result[0]["source"] and "items" not in result[0]["source"]
    assert sources == original


@pytest.mark.parametrize("prompt", ["Remova o ultimo paragrafo e traduza para ingles", "Remova o ultimo paragrafo e gere DOCX", "Nao remova o ultimo paragrafo", "Explique como remover o ultimo paragrafo"])
def test_mixed_or_negated_requests_not_shortcircuited(prompt):
    assert not requests_last_paragraph_removal(prompt)


def test_pdf_paragraph_deletion_preserves_other_text_graphics_and_pages():
    with pymupdf.open() as document:
        first = document.new_page()
        first.insert_text((40, 60), "First page must stay identical.")
        page = document.new_page()
        page.draw_rect((30, 30, 400, 400), color=(0, 0, 1))
        page.insert_text((40, 60), "Keep this first paragraph.")
        page.insert_text((40, 120), "Remove this final paragraph.\nIt spans two lines.")
        original = document.tobytes()
    snapshot = inspect_document(original, "pdf")
    complete = AsyncMock(side_effect=AssertionError("No model needed for a literal deletion"))
    edits = asyncio.run(propose_document_edits(snapshot, "Remova o ultimo paragrafo", complete))
    data, report = apply_document_edits(snapshot, edits)
    with pymupdf.open(stream=original, filetype="pdf") as before, pymupdf.open(stream=data, filetype="pdf") as after:
        assert len(after) == 2
        assert before[0].get_pixmap().samples == after[0].get_pixmap().samples
        assert "Keep this first paragraph." in after[1].get_text()
        assert "Remove this final" not in after[1].get_text()
        assert "two lines" not in after[1].get_text()
        assert before[1].get_drawings() == after[1].get_drawings()
    assert not snapshot.inventory.get("reconstructed_pages")
    complete.assert_not_awaited()


def test_docx_removes_last_nonempty_paragraph_only():
    from docx import Document
    document = Document()
    document.add_paragraph("Keep this paragraph.")
    document.add_paragraph("Remove this paragraph.")
    document.add_paragraph("")
    document.sections[0].header.paragraphs[0].text = "Preserve header"
    document.sections[0].footer.paragraphs[0].text = "Preserve footer"
    stream = io.BytesIO()
    document.save(stream)
    snapshot = inspect_document(stream.getvalue(), "docx")
    edits = asyncio.run(propose_document_edits(snapshot, "Delete the last paragraph.", AsyncMock()))
    data, _ = apply_document_edits(snapshot, edits)
    actual = Document(io.BytesIO(data))
    assert [p.text for p in actual.paragraphs] == ["Keep this paragraph.", "", ""]
    assert actual.sections[0].header.paragraphs[0].text == "Preserve header"
    assert actual.sections[0].footer.paragraphs[0].text == "Preserve footer"


def test_generated_pdf_deletion_removes_paragraph_not_just_its_final_line():
    from neveai.utils.generated_files import build_generated_file
    first = "As batatas sao alimentos muito comuns e oferecem energia para o dia. " * 8
    middle = "O preparo das batatas depende da receita. " * 8
    last = "O consumo equilibrado contribui para a saude. " * 8
    data = build_generated_file("batatas.pdf", "# Batatas\n\n" + first + "\n\n" + middle + "\n\n" + last, "pdf")[1]
    snapshot = inspect_document(data, "pdf")
    edits = asyncio.run(propose_document_edits(snapshot, "Remova o ultimo paragrafo", AsyncMock()))
    output, _ = apply_document_edits(snapshot, edits)
    with pymupdf.open(stream=output, filetype="pdf") as document:
        text = re.sub(r"\s+", " ", document[0].get_text())
        assert first.strip() in text
        assert middle.strip() in text
        assert "consumo equilibrado" not in text
