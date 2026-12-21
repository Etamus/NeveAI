"""Exercise a saved web reply in the isolated runner without updating chat history."""
import argparse
import asyncio
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

from neveai.utils import artifact_edit, coding_agent, generated_code_review


def read_reply(chat_id):
    db_path = Path(__file__).resolve().parents[1] / "backend/data/neve.db"
    with sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True) as db:
        raw, = db.execute("select chat from chat where id=?", (chat_id,)).fetchone()
    history = json.loads(raw)["history"]
    turns = history["messages"]
    last = turns[history["currentId"]]
    request = turns[last["parentId"]] if last["role"] == "assistant" else last
    original = turns[request["parentId"]]
    messages = []
    turn = request
    while turn:
        messages.append({"role": turn["role"], "content": turn["content"]})
        turn = turns.get(turn.get("parentId"))
    revisions = [f for f in original.get("files", []) if f.get("source") == "artifact-edit"]
    if len(revisions) == 1:
        with sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True) as db:
            filename, path, meta = db.execute(
                "select filename, path, meta from file where id=? and user_id=(select user_id from chat where id=?)",
                (revisions[0]["id"], chat_id),
            ).fetchone()
        meta = json.loads(meta)
        path = Path(path).resolve()
        if (not path.is_relative_to((db_path.parent / "uploads").resolve()) or
                meta.get("source") != "artifact-edit" or meta.get("chat_id") != chat_id or
                path.stat().st_size > artifact_edit.MAX_SOURCE or meta.get("coding_project") or meta.get("coding_regressions")):
            raise ValueError("Expected an isolated single-file revision without saved probes")
        target = {"name": filename, "source": path.read_text(encoding="utf-8")}
    else:
        target = generated_code_review.locate_review(original["output"])[-1]
    return messages[::-1], original["model"], target


def browser_program():
    return """
import {offlinePreview} from './backend/project_agent/offline-preview.mjs';
import {runBrowserCheck} from './backend/project_agent/browser-check.mjs';
let input=''; process.stdin.setEncoding('utf8'); for await(const chunk of process.stdin) input+=chunk;
for(const strictPreviewScripts of [true,false]){
  const {html,options}=offlinePreview(input,{strictPreviewScripts,smokeStart:true,observe:true});
  const result=await runBrowserCheck(html,options);
  console.log(JSON.stringify({strictPreviewScripts,status:result.status,errors:result.errors,
    locations:result.errorLocations,interactions:result.interactions}));
  if (process.argv[1]==='passed' && result.status!=='passed') process.exitCode=1;
}
"""


async def repair(messages, model, target, port, timeout, trace, isolated=False):
    import httpx

    with httpx.Client(timeout=4, trust_env=False) as client:
        runtime = client.get("http://127.0.0.1:8080/llamacpp/media-state").raise_for_status().json()
        base = f"http://127.0.0.1:{port}"
        slots = client.get(base + "/slots").raise_for_status().json()
        assert not runtime["busy"] and not runtime["standalone_media_active"]
        assert [item["id"] for item in runtime["loaded_models"]] == ([] if isolated else [model])
        assert slots and not any(slot["is_processing"] for slot in slots)
        served = client.get(base + "/v1/models").raise_for_status().json()["data"][0]["id"]
        assert Path(served).stem == model.removeprefix("local/")
    async def reasoning(_):
        return "qwen4_effort"
    async def emit(event):
        if event["type"] == "status":
            print(event["data"]["description"], flush=True)
    sys.modules["neveai.routers.llamacpp"] = SimpleNamespace(model_manager=SimpleNamespace(
        _ports={model:port}, _loaded={model:SimpleNamespace(n_ctx=slots[0]["n_ctx"])},
        is_model_loaded=lambda _:True, get_reasoning_control=reasoning))
    sys.modules["neveai.socket.main"] = SimpleNamespace(get_event_emitter=lambda _:emit)
    source = None
    def keep(data, *_args, **_kw):
        nonlocal source
        source = data
        return {"id":"test-only","url":"/test-only"}
    artifact_edit.save_output = keep
    artifact_edit.screenshot_reference = lambda *_:None
    if trace:
        stream = artifact_edit.completion_stream
        async def traced(client, payload, *rest):
            result = await stream(client, payload, *rest)
            choice = result["choices"][0]
            message = choice["message"]
            print(choice["finish_reason"], str(message.get("tool_calls") or message.get("content"))[:500], flush=True)
            return result
        artifact_edit.completion_stream = traced
    metadata = {}
    await coding_agent.configure_review({"messages":messages}, metadata, {}, model, "test")
    target.update(mode="edit", instruction=metadata["coding_review"]["instruction"],
                  project_context=metadata["coding_review"]["project_context"])
    print("Selected edit:", target["name"], len(target["source"]), flush=True)
    await asyncio.wait_for(artifact_edit.edit_completion(
        SimpleNamespace(headers={}), {"artifact_edit":target},
        {"chat_id":"local:code-replay","message_id":"test","coding_language":"pt-BR"},
        model, "test", True), timeout)
    assert source and source != target["source"].encode()
    return source


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("chat_id")
    parser.add_argument("--port", type=int)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--isolated", action="store_true", help="Use a dedicated local server with the UI idle and unloaded")
    parser.add_argument("--timeout", type=int, default=160)
    parser.add_argument("--revision-out", type=Path)
    args = parser.parse_args()
    messages, model, target = read_reply(args.chat_id)
    subprocess.run(["node","--input-type=module","-e",browser_program()],
                   input=target["source"].encode(), check=True)
    if args.port:
        revised = asyncio.run(repair(messages, model, target, args.port, args.timeout, args.trace, args.isolated))
        subprocess.run(["node","--input-type=module","-e",browser_program(),"passed"], input=revised, check=True)
        if args.revision_out:
            with args.revision_out.open("xb") as output:
                output.write(revised)
