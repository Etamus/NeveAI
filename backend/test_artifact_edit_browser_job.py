"""Opt-in integration check: actual bridge/job, local Chromium, no inference server."""
import asyncio
import json
import os
import sys
import tempfile

import pytest
from neveai.utils import artifact_edit as editor


@pytest.mark.skipif(sys.platform != "win32" or os.getenv("NEVE_TEST_BROWSER_JOB") != "1",
                    reason="Requires the installed Windows browser and file editor")
def test_real_job_runs_and_rejects_the_first_behavioral_regression():
    source = '<button id="inc" onclick="this.textContent=1">0</button>'
    task = {"type": "start", "mode": "edit", "instruction": "Change the click result to 3",
            "model": "recorded", "source": source, "filename": "counter.html", "contextWindow": 8192}
    checks = [{"selector": "#inc", "action": "click"}, {"selector": "#inc", "assert": "text", "value": "3"}]
    attempts = []

    async def infer(body):
        system = body["messages"][0]["content"]
        if system.startswith("Design"):
            data = {"checks": checks}
        else:
            attempts.append(body)
            if len(attempts) == 2:
                assert "Browser verification failed" in body["messages"][1]["content"]
            data = {"edits": [["textContent=1", "textContent=" + ("2" if len(attempts) == 1 else "3")]]}
        return {"choices": [{"message": {"content": json.dumps(data)}}], "usage": {"total_tokens": 100}}

    async def step(_text):
        pass

    # Match the deployed working directory rather than the developer's TEMP.
    from neveai.config import CACHE_DIR
    parent = CACHE_DIR / "project-agent"
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, ignore_cleanup_errors=True) as scratch:
        result = asyncio.run(editor._worker(task, infer, step, editor.node_executable(), scratch))
    assert result.get("ok"), result.get("reason")
    assert result["source"] == source.replace("textContent=1", "textContent=3")
    assert len(attempts) == 2
