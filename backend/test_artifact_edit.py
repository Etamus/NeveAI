import asyncio
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from neveai.utils import artifact_edit as editor


@pytest.mark.parametrize("name", ["../a", ".git/config", "a\\b", "CON.txt", "a.js ", "C:demo", "x\n.js"])
def test_only_single_plain_filename(name):
    with pytest.raises(editor.EditError):
        editor.edit_target({"name": name, "source": "abc"})


@pytest.mark.parametrize("name", ["aplicação.js", "README", "legenda.srt", "imagem.svg"])
def test_text_not_bound_to_web_extensions(name):
    assert editor.edit_target({"name": name, "source": "ç\r\n"}) == (name, "ç\r\n")


@pytest.mark.parametrize("source", [None, {}, "", "abc\x00def", "é" * (editor.MAX_SOURCE // 2 + 1)],
                         ids=["missing", "object", "empty", "binary", "too-large"])
def test_rejects_nontext_and_oversized_source(source):
    with pytest.raises(editor.EditError):
        editor.edit_target({"name": "nota", "source": source})


@pytest.mark.skipif(sys.platform != "win32", reason="Windows job limits")
def test_close_job_reaps_worker():
    proc = subprocess.Popen([sys._base_executable, "-I", "-c", "import time;time.sleep(20)"])
    try:
        job = editor._job(proc.pid)
        job.Close()
        proc.wait(timeout=3)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


@pytest.mark.parametrize("result_kind", ["persisted", "temporary", "rejected", "unchanged"])
def test_edit_routes_one_source_and_only_publishes_success(monkeypatch, result_kind):
    uid, mid = "user", "local/test"
    emitter = AsyncMock()
    manager = SimpleNamespace(_ports={mid: 1234}, _loaded={mid: SimpleNamespace(n_ctx=1024)},
                              is_model_loaded=lambda m: m == mid, get_reasoning_control=AsyncMock(return_value="none"))
    monkeypatch.setitem(sys.modules, "neveai.routers.llamacpp", SimpleNamespace(model_manager=manager))
    monkeypatch.setitem(sys.modules, "neveai.socket.main", SimpleNamespace(get_event_emitter=lambda metadata: emitter))
    monkeypatch.setattr(editor, "node_executable", lambda: "test-node")
    saved = {"id": "f", "name": "placar.js", "url": "/api/v1/files/f/content"}
    saver = Mock(return_value=saved)
    monkeypatch.setattr(editor, "save_output", saver)
    before = "let score = 2;"

    async def worker(start, infer, step, node):
        assert start["source"] == before and start["filename"] == "placar.js"
        assert start["stack_symbols"] == ["score"]
        assert start["diagnostic"] == "score is not defined" and start["contextWindow"] == 1024
        assert "DO NOT REPLAY" not in str(start)
        return {"ok": result_kind != "rejected", "source": before if result_kind == "unchanged" else "let score = 1;"}

    monkeypatch.setattr(editor, "drive", worker)
    form = {"messages": [{"role": "assistant", "content": "DO NOT REPLAY"},
                         {"role": "user", "content": "score is not defined"}],
            "artifact_edit": {"name": "placar.js", "source": before, "stack_symbols": ["score", "injected", "file.js:22"]}}
    metadata = {"chat_id": "local:test" if result_kind == "temporary" else "chat", "message_id": "test"}
    request = SimpleNamespace(headers={}, is_disconnected=AsyncMock(return_value=False))
    run = editor.edit_completion(request, form, metadata, mid, uid, False)
    if result_kind in {"unchanged", "rejected"}:
        with pytest.raises(editor.EditError):
            asyncio.run(run)
        saver.assert_not_called()
        assert "pending_generated_files" not in metadata
    else:
        reply = asyncio.run(run)
        assert saver.call_args.args[:2] == (b"let score = 1;", "placar.js")
        assert form["artifact_edit"]["source"] == before
        assert reply["choices"][0]["message"]["content"] == "Arquivo editado."
        if result_kind == "persisted":
            assert metadata["pending_generated_files"] == [saved]
        else:
            assert any(call.args[0].get("type") == "chat:message:files" for call in emitter.call_args_list)


def test_stack_evidence_is_ordered_bounded_and_never_changes_diagnostic_or_source():
    target = {"source": "let $top, next_2, dropped, notPartial; // unchanged",
              "stack_symbols": ["$top", "Partial", "next_2", "https://x:1", "dropped"]}
    raw = 'Cannot read properties of undefined (reading "position")'
    assert editor.repair_evidence(target, raw) == {"diagnostic": raw, "stack_symbols": ["$top", "next_2"]}
    for frames in (None, "$top", [None, {}, "é", "a" * 81], ["next_2.x", "next_2()", "", " next_2"]):
        assert editor.repair_evidence({**target, "stack_symbols": frames}, raw) == {"diagnostic": raw}
    assert editor.repair_evidence({"source": "x", "diagnostic": raw}, "other text") == {"diagnostic": raw}
