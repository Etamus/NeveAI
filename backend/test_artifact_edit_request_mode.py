import pytest

from neveai.utils.artifact_edit import EditError, edit_instruction, edit_target, preview_context


def test_edit_instruction_is_not_a_runtime_diagnostic():
    target = {"mode": "edit", "source": "let n=1;", "name": "main.js",
              "instruction": "Double the value", "diagnostic": "unrelated"}
    assert edit_instruction(target) == {"mode": "edit", "instruction": "Double the value"}
    with pytest.raises(EditError):
        edit_instruction({"source": "let n=1;", "diagnostic": "failure"})
    for name in ("note.srt", "sheet.xlsx", "note.md"):
        with pytest.raises(EditError):
            edit_instruction({**target, "name": name})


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


def test_creation_is_not_an_edit_target():
    request = {"mode": "create", "source": "", "workbench": True, "instruction": "Make a scoreboard"}
    with pytest.raises(EditError):
        edit_target(request)
