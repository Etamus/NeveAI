import asyncio
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from neveai.utils import generated_code_review as review


def message(content):
    return {"role":"assistant", "type":"message", "content":[{"type":"output_text","text":content}]}


@pytest.mark.parametrize("suffix", ["\n```", "\r\n  ~~~~ \r\n", "\n\n````\n"])
def test_raw_html_with_only_a_closing_fence_is_reviewable(suffix):
    source = '<!DOCTYPE html>\n<html><body><script>const x = "```";</script></body></html>'
    output = [message(source + suffix)]
    part, begin, end, target = review.locate_review(output)
    assert part["text"][begin:end] == target["source"] == source
    assert part["text"][end:] == suffix
    assert target["name"] == "index.html"
    assert review.locate_review([message(source + "\n```js\nunfinished")]) is None
    assert review.locate_review([message(source[:-7] + suffix)]) is None


@pytest.mark.parametrize("tag,filename", [
    ("python main.py","main.py"), ("rust","code.rs"), ("C++","code.cpp"),
    ("C#","code.cs"), ("ruby","code.rb"), ("go","code.go"), ("bash","code.sh"),
    ("java","code.java"), ("php","code.php"), ("powershell","code.ps1"),
])
def test_single_program_review_keeps_language(tag,filename):
    result = review.locate_review([message(fenced(tag, "source"))])
    assert result[-1]["name"] == filename
    assert result[-1]["source"].strip() == "source"
    revisions = list(review.review_targets([message(fenced(tag, "source")+"\n"+fenced(tag, "other"))]))
    assert revisions[0][-1]["source"].strip() == "other"
    assert len(revisions) == (1 if "main.py" in tag else 2)


def test_review_locates_code_not_thinking_and_preserves_named_entry_and_siblings(monkeypatch):
    css = '@import "theme.css";\np{}\n'
    markdown = "Aqui está **Faroeste Solar**.\n\n```html Faroeste.html\n<html>broken</html>\n```\n\n```css ui.css\n" + css + "```\n\nBoa diversão."
    output = [{"type":"reasoning","role":"assistant","content":[{"type":"output_text","text":"```html\nignored\n```"}]}, message(markdown)]
    edit = AsyncMock(side_effect=[(css, None), ("<html>fixed</html>", {"input_tokens":42})])
    monkeypatch.setattr(review,"edit_completion",edit)
    metadata = {"coding_language":"pt-BR", "coding_review":{"runtime_id":"local/q", "instruction":"Build a game","project_context":[]}}
    result = asyncio.run(review.review_generated_code(SimpleNamespace(headers={}),metadata,"user",output,"stop"))
    assert result == ({"input_tokens":42}, True)
    target = edit.await_args.args[1]["artifact_edit"]
    assert target["name"] == "Faroeste.html"
    assert target["preview_files"] == [{"path":"Faroeste.html","content":"<html>broken</html>\n"},{"path":"ui.css","content":css}]
    assert edit.await_args.kwargs["reviewing"] is True
    assert output[1]["content"][0]["text"] == markdown.replace("broken","fixed")
    assert "ignored" in output[0]["content"][0]["text"]


def fenced(language, code):
    return f"```{language}\n{code}\n```"


@pytest.mark.parametrize("separator", ["", "\r\n", "</think>", "\n</think>\n"])
def test_review_edits_only_last_standalone_html_revision(monkeypatch, separator):
    first = "<!DOCTYPE html><html><body><script>steams.push(1);const steams=[];</script></body></html>"
    second = '<!doctype html>\r\n<HTML lang="pt-BR"><body>nova versão</body></HTML>'
    prefix = first + separator + "<html><body>draft</body></html>" + separator
    suffix = "\r\n```"
    out = [message(prefix + second + suffix)]
    spec = {"runtime_id": "local/q", "instruction": "Build a page", "project_context": []}
    changed = second.replace("nova versão", "revisado")
    edit = AsyncMock(return_value=(changed, None))
    monkeypatch.setattr(review, "edit_completion", edit)
    result = asyncio.run(review.review_generated_code(None, {"coding_review": spec}, "user", out, "stop"))
    assert result == (None, True)
    edit.assert_awaited_once()
    target = edit.await_args.args[1]["artifact_edit"]
    assert target["source"] == second
    assert target["name"] == "index.html"
    assert out == [message(prefix + changed + suffix)]


@pytest.mark.parametrize("literal", [
    '<script>const copy = "</html><!doctype html><html></html>"</script>',
    '<style>p::before { content: "</html><html>" }</style>',
    '<!-- </html></think><html> -->',
    '<textarea></html><html>example</html></textarea>',
    '<title></html><html></title>',
])
def test_document_markers_inside_content_do_not_start_another_revision(literal):
    source = '<html><head></head><body>' + literal + '</body></html>'
    for prefix in ("", "<html>earlier</html>\n"):
        assert review.locate_review([message(prefix + source)])[-1]["source"] == source


def test_adjacent_html_in_one_fence_preserves_named_dependencies_and_previous_revision():
    first = "<html>earlier</html>"
    latest = '<html><body><script src="ui.js"></script></body></html>'
    text = fenced("html page.html", first + latest) + "\n" + fenced("js ui.js", "boot();")
    _, begin, end, target = review.locate_review([message(text)])
    assert target["source"] == text[begin:end] == latest + "\n"
    assert target["preview_files"] == [{"path":"page.html","content":latest+"\n"},
                                      {"path":"ui.js","content":"boot();\n"}]


def test_unfinished_html_revision_is_not_sent_as_a_combined_document():
    source = '<html>old</html></think><html><body><script>const marker = "</html>'
    assert review.locate_review([message(source)]) is None


@pytest.mark.parametrize("passed", [True, False])
def test_continued_script_is_reviewed_in_its_original_scope_and_collapsed_only_after_browser_pass(monkeypatch, passed):
    html = "<html><body><script>const initial=5;</script></body></html>"
    text = ("Save as `game.html`.\n\n" + fenced("html", html)
            + "\n\n## Parte 2\n\nCole antes de `</script>`:\n"
            + fenced("javascript", "document.body.textContent=initial;") + "\n\nDone.")
    async def check(_request, form, *_args, **_kwargs):
        target = form["artifact_edit"]
        assert target["name"] == "game.html"
        assert "const initial=5;\ndocument.body.textContent=initial;\n</script>" in target["source"]
        assert "preview_files" not in target
        if passed:
            target["review_browser_passed"] = True
        return target["source"], None
    monkeypatch.setattr(review, "edit_completion", check)
    metadata = {"coding_review":{"runtime_id":"local/q","instruction":"Build a game","project_context":[]}}
    out = [message(text)]
    assert asyncio.run(review.review_generated_code(None, metadata, "user", out, "stop")) == (None, passed)
    final = out[0]["content"][0]["text"]
    if passed:
        assert len(list(review.code_blocks(final))) == 1
        assert final.startswith("Save as") and final.endswith("Done.") and "Parte 2" not in final
    else:
        assert final == text


def test_named_web_files_are_inlined_at_their_reference_and_unlinked_languages_can_be_assembled():
    html = ('<!doctype html><html><head><link rel="stylesheet" href="./theme.css" media="screen">'
            '<script defer src="logic.js"></script></head><body><button id="test"></button></body></html>')
    css = "#test { color: red; }"
    js = "document.querySelector('#test').textContent='Ready';"
    for page in (html, re.sub(r"<link[^>]+>|<script[^>]+></script>", "", html)):
        out = [message("\n\n".join([fenced("css theme.css", css), fenced("html index.html", page), fenced("js logic.js", js)]))]
        _, _, _, target = review.locate_review(out)
        assert target["consolidated"]
        assert css in target["source"] and js in target["source"]
        assert "href=" not in target["source"] and "src=" not in target["source"]
        assert target["source"].index(js) > target["source"].index("<button")
        if page == html:
            assert 'media="screen"' in target["source"]


def test_ordered_html_fragments_are_joined_but_full_alternatives_and_unrelated_fences_are_not():
    first = fenced("html", "<!doctype html><html><body><main>")
    rest = fenced("html", "Ready</main></body></html>")
    full = fenced("html", "<html><body>Independent</body></html>")
    assert review.consolidated_review(first + "\n\n## Part 2\n\n" + rest)
    assert not review.consolidated_review(full + "\n\n## Part 2\n\n" + full)
    assert not review.consolidated_review(first + "\n\n" + rest)
    assert not review.consolidated_review(first + "\n\n" + fenced("python", "print('other')") + "\n\n## Part 2\n\n" + rest)


def test_missing_assets_and_separate_module_imports_are_not_misrepresented_as_one_file():
    html = fenced("html", '<script type="module" src="./ui.js"></script>')
    assert not review.consolidated_review(html + "\n" + fenced("css", "p{}"))
    assert not review.consolidated_review(html + "\n" + fenced("js ui.js", 'import {x} from "./other.js";'))


def test_review_does_not_replace_prose_or_retry_a_truncated_response(monkeypatch):
    edit = AsyncMock()
    monkeypatch.setattr(review,"edit_completion",edit)
    metadata = {"coding_review":{"runtime_id":"local/q","instruction":"Build a game","project_context":[]}}
    for text, finish in [("No code in this answer.", "stop"), ("```html\n<main>Oops", "stop"),
                         ("```html\n<main>Oops\n```", "length")]:
        output = [message(text)]
        assert asyncio.run(review.review_generated_code(None,metadata,"user",output,finish)) == (None,False)
        assert output[0]["content"][0]["text"] == text
    edit.assert_not_awaited()


def test_reviews_every_current_program_even_when_prompt_is_ambiguous(monkeypatch):
    text = fenced("js a.js", "let a=0") + "\nExplanation\n" + fenced("python b.py", "x=0")
    output = [message(text)]
    spec = {"runtime_id":"local/q","instruction":"Isso","project_context":[]}
    edit = AsyncMock(side_effect=[("x=11",None), ("let a=123",None)])
    monkeypatch.setattr(review,"edit_completion",edit)
    assert asyncio.run(review.review_generated_code(None, {}, "user", output, "stop")) == (None, False)
    edit.assert_not_awaited()
    assert asyncio.run(review.review_generated_code(None, {"coding_review":spec}, "user", output, "stop")) == (None, True)
    assert output == [message(text.replace("a=0", "a=123").replace("x=0","x=11"))]
    assert [c.args[1]["artifact_edit"]["name"] for c in edit.await_args_list] == ["b.py","a.js"]


def test_unexpected_review_failure_preserves_the_complete_original(monkeypatch):
    monkeypatch.setattr(review, "edit_completion", AsyncMock(side_effect=RuntimeError("unavailable reviewer")))
    text = "Resposta normal.\n```html Game.html\n<title>Faroeste</title>\n```"
    output = [message(text)]
    metadata = {"coding_review":{"runtime_id":"local/q","instruction":"Build a game","project_context":[]}}
    assert asyncio.run(review.review_generated_code(None,metadata,"user",output,"stop")) == (None,False)
    assert output == [message(text)]


@pytest.mark.parametrize("page_first", [True, False])
def test_preview_uses_updated_dependencies_without_moving_other_fences(monkeypatch, page_first):
    page = fenced("html index.html", '<html><script type="module" src="ui.js"></script></html>')
    module = fenced("js ui.js", 'import {x} from "./other.js"; run(x);')
    text = "\n".join([page,module] if page_first else [module,page])
    output = [message(text)]
    calls = []
    async def check(request, form, *args, **kwargs):
        target = form["artifact_edit"]
        calls.append(target["name"])
        if target["name"] == "ui.js":
            return target["source"].replace("run(x)", "display(x)"), None
        assert "display(x)" in target["preview_files"][1]["content"]
        return target["source"].replace("<html>", "<html lang='en'>"), None
    monkeypatch.setattr(review,"edit_completion",check)
    spec = {"runtime_id":"local/q","instruction":"Show x","project_context":[]}
    assert asyncio.run(review.review_generated_code(None, {"coding_review":spec}, "user", output, "stop")) == (None, True)
    assert calls == ["ui.js","index.html"]
    assert output == [message(text.replace("run(x)","display(x)").replace("<html>", "<html lang='en'>"))]


def test_inline_thought_is_not_a_review_target():
    hidden = '<details type="reasoning">\n' + fenced("js", "hidden()") + '\n</details>\n'
    part, begin, end, target = review.locate_review([message(hidden + '<svg><path/></svg>')])
    assert target["name"] == "code.svg"
    assert part["text"][begin:end] == "<svg><path/></svg>"


@pytest.mark.skipif(not os.getenv("NEVE_TEST_GENERATED_REVIEW_PORT"), reason="Requires the idle Qwen4 and the saved game")
def test_saved_normal_answer_is_reviewed_and_reports_live_usage_in_portuguese(monkeypatch):
    port = int(os.environ["NEVE_TEST_GENERATED_REVIEW_PORT"])
    base = f"http://127.0.0.1:{port}"
    slots = httpx.get(base + "/slots").json()
    assert all(not slot["is_processing"] for slot in slots)
    model = httpx.get(base + "/v1/models").json()["data"][0]["id"]
    assert "Qwen4" in model
    manager = SimpleNamespace(_ports={model: port}, _loaded={model: SimpleNamespace(n_ctx=slots[0]["n_ctx"])},
                              is_model_loaded=lambda _: True, get_reasoning_control=AsyncMock(return_value="qwen4_effort"))
    monkeypatch.setitem(sys.modules, "neveai.routers.llamacpp", SimpleNamespace(model_manager=manager))
    emit = AsyncMock()
    monkeypatch.setitem(sys.modules, "neveai.socket.main", SimpleNamespace(get_event_emitter=lambda _: emit))
    db = Path(__file__).parent / "data/neve.db"
    with sqlite3.connect(db.as_uri()+"?mode=ro", uri=True) as conn:
        saved = conn.execute("select chat from chat where id=?", ("ec8b04e6-6ecd-4de3-a611-b40e34e4d95b",)).fetchone()
    turns = json.loads(saved[0])["history"]["messages"]
    user = turns["5af5804c-5af3-4367-9c12-561fc5c17423"]
    reply = turns["840f1a75-4ac8-4d98-bb92-feeb75be826e"]
    output = reply.get("output") or [message(reply["content"].split("</details>")[-1])]
    part, begin, end, target = review.locate_review(output)
    prefix, suffix = part["text"][:begin], part["text"][end:]
    metadata = {"coding_language":"pt-BR","chat_id":"local:qa","message_id":"reply",
                "coding_review":{"runtime_id":model,"instruction":user["content"],"project_context":[]}}
    usage, changed = asyncio.run(review.review_generated_code(
        SimpleNamespace(headers={"accept-language":"en-US"}),metadata,"user",output,"stop"))
    assert changed
    assert part["text"].startswith(prefix) and part["text"].endswith(suffix)
    assert "<title>" in target["source"] and len(part["text"]) > 50000
    events = [call.args[0] for call in emit.await_args_list]
    status = [event["data"]["description"] for event in events if event["type"] == "status"]
    assert status[0] == "Revisando o código gerado."
    assert status[-1] == "Correção aplicada à resposta original."
    snapshots = [event["data"]["usage"] for event in events if event["type"] == "chat:completion"]
    assert usage == snapshots[-1]
    assert usage["input_tokens"] > 0 and usage["tokens_per_second"] > 0
    assert any(entry["coding_inference_call"] == usage["coding_inference_call"] and
               0 < entry["output_tokens"] < usage["output_tokens"] for entry in snapshots), "Expected live progress before the final usage"
