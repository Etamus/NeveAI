"""Verify the Studio tool poster uses the requested source time and not the import cover."""
import asyncio
import io
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from neveai.routers import video_edit as studio


def test_midpoint_and_invalid_time(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "ROOT", tmp_path)
    user = SimpleNamespace(id="tool-poster-test")
    directory = studio.workspace(user)
    media = uuid4()
    source = directory / f"{media.hex}.source"
    subprocess.run([studio.ffmpeg_binary(), "-v", "error", "-f", "lavfi", "-i",
                    "color=c=black:s=96x64:r=10:d=1", "-f", "lavfi", "-i",
                    "color=c=red:s=96x64:r=10:d=2", "-filter_complex",
                    "concat=n=2:v=1:a=0", "-c:v", "libx264", "-f", "mp4", str(source)], check=True)
    (directory / f"{media.hex}.json").write_text(json.dumps(studio.probe(source)))
    async def query():
        for time, red in [(0, False), (1.5, True), (3, True)]:
            frame = await studio.poster(media, time, user)
            image = Image.open(io.BytesIO(frame.body)).convert("RGB")
            assert image.width <= 320 and image.height <= 180
            assert (image.getpixel((10, 10))[0] > 200) == red
        with pytest.raises(HTTPException) as error:
            await studio.poster(media, 4, user)
        assert error.value.status_code == 422
    asyncio.run(query())
