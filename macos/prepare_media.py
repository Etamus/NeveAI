"""Prepare and probe the isolated generators before exposing their controls."""

import asyncio
import sys


def prepare_mesh_postprocess(comfy):
    # ComfyUI's topology operations use int64 reductions unsupported by MPS.
    # Keep the Pixal3D sampler on Metal and move the mesh operations to CPU.
    original = "comfy.model_management.get_torch_device()"
    for name in ("nodes_mesh_postprocess.py", "mesh3d/uv_unwrap/pack.py"):
        path = comfy / "comfy_extras" / name
        source = path.read_text(encoding="utf-8")
        if original in source:
            temporary = path.with_suffix(".macos-tmp")
            temporary.write_text(source.replace(original, 'torch.device("cpu")'), encoding="utf-8")
            temporary.replace(path)


async def prepare(kind):
    async def progress(value):
        print(value, flush=True)

    if kind == "image":
        import httpx
        from neveai.routers.image_fast_generation import COMFY_DIR, neve_image_2s_runtime as runtime

        await runtime._install(progress)
        prepare_mesh_postprocess(COMFY_DIR)
        try:
            base = await runtime._start(progress)
            async with httpx.AsyncClient(base_url=base, timeout=10) as client:
                response = await client.get("/system_stats")
                response.raise_for_status()
                if not any(device.get("type") == "mps" for device in response.json()["devices"]):
                    raise RuntimeError("ComfyUI iniciou sem o dispositivo Metal (MPS).")
        finally:
            await runtime._stop()
    elif kind == "music":
        from neveai.routers.music_generation import ace_step_runtime as runtime, _runtime_python

        await runtime.ensure_installed(progress)
        await runtime._run_setup_command([
            str(_runtime_python()), "-c",
            "import acestep.api_server, mlx.core, torch; assert torch.backends.mps.is_available()",
        ])


if __name__ == "__main__":
    asyncio.run(prepare(sys.argv[1]))
