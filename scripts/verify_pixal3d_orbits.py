"""Exercise the installed Pixal3D worker without writing to the chat or library."""
import argparse
import asyncio
import json
import struct
import tempfile
from pathlib import Path

from PIL import Image, ImageOps
from neveai.routers.model3d_generation import VIEW_ORDER, mesh_runtime


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", nargs="+", action="append", required=True, metavar="IMAGE")
    parser.add_argument("--quality", choices=["standard", "draft", "high"], default="standard")
    parser.add_argument("--seed", type=int, default=41629)
    args = parser.parse_args()
    for case in args.case:
        if not 2 <= len(case) <= 4:
            parser.error("Each case takes two to four images in front/back/right/left order")
        job = Path(tempfile.mkdtemp(prefix=f"rig-qa-{len(case)}-", dir="logs")).resolve()
        print("JOB", job, flush=True)
        views = []
        for side, file in zip(VIEW_ORDER, case):
            name = "reference.png" if not views else side + ".png"
            with Image.open(file) as raw:
                im = ImageOps.exif_transpose(raw).convert("RGBA")
                im.thumbnail((1536, 1536), Image.Resampling.LANCZOS)
                alpha = im.getchannel("A").getextrema()[0] < 255
                im.save(job / name)
            views.append((side, name, alpha))

        async def progress(n):
            print(job.name, n, flush=True)
        output = await mesh_runtime.generate(job, views[0][2], progress, additional_views=views[1:],
                                             quality=args.quality, seed=args.seed)
        with output.open("rb") as file:
            header = file.read(20)
            assert header[:4] == b"glTF" and struct.unpack_from("<I", header, 8)[0] == output.stat().st_size
            scene = json.loads(file.read(struct.unpack_from("<I", header, 12)[0]))
            assert scene["textures"] and "POSITION" in scene["meshes"][0]["primitives"][0]["attributes"]
        print("Verified textured GLB:", output, output.stat().st_size, flush=True)


if __name__ == "__main__":
    asyncio.run(main())
