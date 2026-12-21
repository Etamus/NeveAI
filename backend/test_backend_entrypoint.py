"""Smoke-test the same ASGI entry point loaded by iniciar.bat."""

import os
from pathlib import Path
import subprocess
import sys


def test_launcher_imports_backend_and_serves_health(tmp_path):
    # A fresh interpreter catches broken cross-module imports even when other
    # tests have already imported or mocked individual routers.
    (tmp_path / "static").mkdir()
    env = dict(os.environ, DATA_DIR=str(tmp_path), STATIC_DIR=str(tmp_path / "static"),
               FRONTEND_BUILD_DIR=str(tmp_path / "frontend"), OFFLINE_MODE="true",
               HF_HUB_OFFLINE="1", ENABLE_DB_MIGRATIONS="true",
               DATABASE_URL=f"sqlite:///{(tmp_path / 'startup.db').as_posix()}")
    result = subprocess.run(
        [sys.executable, "-c", """
from fastapi.testclient import TestClient
from uvicorn.importer import import_from_string

app = import_from_string("neveai.main:app")
response = TestClient(app).get("/health")
response.raise_for_status()
assert response.json()["status"] is True
"""],
        cwd=Path(__file__).resolve().parent, env=env, capture_output=True,
        timeout=90, text=True, encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0, result.stderr[-4000:]
