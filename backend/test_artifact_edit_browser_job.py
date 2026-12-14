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
def test_pi_job_reviews_and_repairs_through_the_production_bridge():
    source = ('<!doctype html><html><body><button id="go">Start</button>'
              '<script>throw Error("Broken on load");</script></body></html>')
    task = {"type": "start", "mode": "review", "workbench": True, "source": source, "filename": "Board.html",
            "model": "recorded", "contextWindow": 8192, "instruction": "Create a board initially showing Done"}
    tools = []
    steps = []
    screenshots = []

    async def infer(body):
        assert not tools
        tools.extend(tool["function"]["name"] for tool in body["tools"])
        arguments = json.dumps({"edits": [{"old": 'throw Error("Broken on load")',
                                           "replacement": 'document.getElementById("go").textContent="Done"'}]})
        msg = {"tool_calls": [{"id": "call_test", "function": {"name": "patch", "arguments": arguments}}]}
        return {"choices": [{"message": msg, "finish_reason": "tool_calls" if "tool_calls" in msg else "stop"}],
                "usage": {"total_tokens": 100}}

    async def step(text, *, screenshot=None):
        steps.append(text)
        if screenshot:
            screenshots.append(editor.screenshot_reference(screenshot, "fixture", "local:test"))

    from neveai.config import CACHE_DIR
    parent = CACHE_DIR / "project-agent"
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, ignore_cleanup_errors=True) as scratch:
        result = asyncio.run(editor._worker(task, infer, step, editor.node_executable(), scratch))
    assert result.get("ok"), result.get("reason")
    assert 'textContent="Done"' in result["source"]
    assert "patch" in tools
    assert steps[-1] == "No errors in the checks that ran."
    assert len(screenshots) == 2 and all(item.get("inline") for item in screenshots)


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
        if system.startswith("Propose one browser behavior test"):
            msg = {"content": json.dumps({"checks": checks})}
        else:
            attempts.append(body)
            n = len(attempts)
            assert n <= 2
            args = {"edits": [{"old": f"textContent={n}", "replacement": f"textContent={n+1}"}]}
            msg = {"tool_calls": [{"id": f"patch_{n}", "function": {"name":"patch", "arguments":json.dumps(args)}}]}
        return {"choices": [{"message": msg, "finish_reason":"tool_calls" if "tool_calls" in msg else "stop"}], "usage": {"total_tokens": 100}}

    async def step(_text, **_evidence):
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
