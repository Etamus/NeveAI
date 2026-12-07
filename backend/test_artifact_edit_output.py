"""The editor publishes a new file record, never a replacement for the source."""
import sys
from types import SimpleNamespace

import pytest

from neveai.utils import artifact_edit as editor


@pytest.mark.parametrize("name,source,expected", [
    ("artifact.html", "<title>Placar &amp; resultados</title>", "Placar & resultados.html"),
    ("placar.html", "<title>Outro nome</title>", "placar.html"),
    ("artifact-2.svg", "<svg><title>Dia/noite?</title></svg>", "Dia noite.svg"),
    ("artifact.html", "<title>../CON</title>", "_CON.html"),
    ("artifact.html", "<title>unfinished", "artifact.html"),
])
def test_output_filename_preserves_authored_names_and_uses_safe_titles(name, source, expected):
    actual, meta = editor.revision_identity(name, source)
    assert actual == expected
    assert editor.edit_target({"name": actual, "source": source}) == (actual, source)
    if expected != name:
        assert meta["edit_source_name"] == name
    else:
        assert not meta


@pytest.mark.parametrize("accept", [True, False])
def test_publish_separate_revision_or_leave_only_original(tmp_path, monkeypatch, accept):
    original = tmp_path / "original_note.txt"
    original.write_bytes(b"first version")
    records = []

    def insert(owner, record):
        records.append((owner, record))
        return accept

    monkeypatch.setitem(sys.modules, "neveai.config", SimpleNamespace(UPLOAD_DIR=tmp_path))
    monkeypatch.setitem(sys.modules, "neveai.models.files", SimpleNamespace(
        FileForm=SimpleNamespace, Files=SimpleNamespace(insert_new_file=insert)))
    args = (b"second version", "note.txt", "text/plain", "artifact-edit", "owner", "chat")
    if accept:
        saved = editor.save_output(*args)
        owner, record = records[0]
        assert owner == "owner" and record.meta["chat_id"] == "chat"
        assert record.filename == saved["name"] == "note.txt"
        assert saved["source"] == "artifact-edit"
        assert saved["url"] == f"/api/v1/files/{record.id}/content"
        assert (tmp_path / (record.id + "_note.txt")).read_bytes() == b"second version"
    else:
        with pytest.raises(editor.EditError):
            editor.save_output(*args)
        assert list(tmp_path.iterdir()) == [original]
    assert original.read_bytes() == b"first version"
