"""Scene extension through the Studio router. NEVE_TEST_REAL_VIDEO=1 also runs local inference."""
import json
import asyncio
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from contextlib import asynccontextmanager
from uuid import uuid4

import av
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from neveai.routers import video_edit as studio


def test_scene_extension(tmp_path, monkeypatch):
    from neveai.routers.video_quality_generation import video15_runtime

    app = FastAPI()
    app.state.config = SimpleNamespace(ENABLE_VIDEO_GENERATION=True, USER_PERMISSIONS={"features":{"video_generation":True}})
    app.include_router(studio.router)
    user = SimpleNamespace(id="studio-extension-test")
    app.dependency_overrides[studio.get_verified_user] = lambda: user
    monkeypatch.setattr(studio, "ROOT", tmp_path)
    directory = studio.workspace(user)
    src = uuid4().hex
    source = directory / f"{src}.source"
    subprocess.run([studio.ffmpeg_binary(), "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=s=256x144:r=24:d=1", "-c:v", "libx264", "-f", "mp4", str(source)], check=True)
    meta = studio.probe(source)
    (directory / f"{src}.json").write_text(json.dumps(dict(meta, id=src, name="bars.mp4")))
    prompt = "The colored shapes drift slowly to the right, camera fixed."
    real = os.getenv("NEVE_TEST_REAL_VIDEO") == "1"
    if not real:
        @asynccontextmanager
        async def idle(*args):
            yield
        monkeypatch.setattr(studio, "clip_device", idle)
        monkeypatch.setattr("neveai.utils.media_standby.media_model_standby", idle)
        async def prepare(progress):
            pass

        async def generate(text, progress, *, image, width, height, frames):
            assert text == prompt and width > height and frames == 124
            assert image[1] == studio.selection_frame(source, meta["videoIndex"], 23/24, 24, width, height)
            return {"video": source.read_bytes()}

        monkeypatch.setattr(video15_runtime, "prepare", prepare)
        monkeypatch.setattr(video15_runtime, "generate", generate)

    with TestClient(app) as client:
        assert "extend" in client.get("/clip-tools").json()
        route = f"/media/{src}/extend"
        op = str(uuid4())
        payload = dict(prompt=prompt, anchor=1, end=1, requestId=op)
        assert client.post(route, json={**payload, "requestId": str(uuid4()), "anchor": 2}).status_code == 422
        response = client.post(route, json=payload)
        assert response.status_code == 200, response.text
        result = response.json()
        output = directory / (result["id"] + ".source")
        with av.open(str(output)) as stream:
            frames = sum(1 for _ in stream.decode(video=0))
        if real:
            assert frames >= 120 and result["audio"] and result["duration"] >= 5
        print("Generated:", frames, "frames;", result)
        assert client.delete("/operations/"+op).status_code == 200
        assert not output.exists() and source.exists()
        if not real:
            started, stopped = Event(), Event()
            async def waiting(*args, **kwargs):
                started.set()
                try:
                    await asyncio.sleep(60)
                finally:
                    stopped.set()
            monkeypatch.setattr(video15_runtime, "generate", waiting)
            op = str(uuid4())
            with ThreadPoolExecutor() as pool:
                pending = pool.submit(client.post, route, json={**payload, "requestId":op})
                assert started.wait(5)
                assert client.delete("/operations/"+op).status_code == 200
                assert stopped.is_set() and pending.result(timeout=5).status_code == 499
            assert list(directory.glob("*.source")) == [source]
            app.state.config.ENABLE_VIDEO_GENERATION=False
            assert "extend" not in client.get("/clip-tools").json()
            assert client.post(route, json=payload).status_code == 403
