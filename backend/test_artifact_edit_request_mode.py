import pytest

from neveai.utils.artifact_edit import EditError, preview_context, repair_evidence


def test_edit_instruction_is_not_a_runtime_diagnostic():
    target = {"mode": "edit", "source": "let n=1;", "name": "main.js",
              "instruction": "Double the value", "diagnostic": "unrelated"}
    assert repair_evidence(target, "old chat") == {"mode": "edit", "instruction": "Double the value"}
    assert repair_evidence({"source": "let n=1;"}, "failure") == {"diagnostic": "failure"}
    for name in ("note.srt", "sheet.xlsx", "note.md"):
        with pytest.raises(EditError):
            repair_evidence({**target, "name": name}, "edit")


def test_preview_uses_only_named_in_memory_siblings_of_the_exact_revision():
    target = {"source": "run()", "preview_entry": "ui/index.html", "preview_target": "ui/app.js",
              "preview_files": [{"path": "ui/index.html", "content": "app"}, {"path": "ui/app.js", "content": "run()"}]}
    assert preview_context(target)["preview_files"]["ui/app.js"] == target["source"]
    assert preview_context({}) == {}
    for bad in ({"preview_target": "missing"}, {"source": "stale"},
                {"preview_files": [{"path": "../app.js", "content": ""}]},
                {"preview_files": target["preview_files"] * 2}):
        with pytest.raises(EditError):
            preview_context({**target, **bad})
