"""Local Pixal3D inference through the pinned native ComfyUI worker.

One reference uses the original MoGe single-view pipeline. Multiple references
use level orbit cameras with one 20-degree horizontal FoV. Supply square,
centered views at a consistent scale. Multiview references are registered
from foreground masks before conditioning; this does not estimate poses. Without a
front view Comfy poses the first available side in its own rig order as front.
"""
import asyncio
import io
import json
import os
import random
import sys
import tempfile
from pathlib import Path

import aiohttp
import httpx
from PIL import Image, ImageOps
from neveai.utils.pinned_media_asset import ensure_pinned_asset
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from neveai.config import CACHE_DIR
from neveai.routers import image_fast_generation as fast
from neveai.routers.stable_diffusion import _file_id_from_image_reference, _read_image_reference_bytes
from neveai.utils.auth import get_verified_user

ROOT = CACHE_DIR / "mesh_generation"
VIEW_ORDER = ("front", "back", "right", "left")
# The UI names positions around the front photograph. Comfy names the object's
# sides: its +X camera (to the viewer's right in the front shot) is named left.
_ORBIT_INPUT = {"front": "front", "back": "back", "right": "left", "left": "right"}
SINGLE_UNET = "pixal3d_int8_convrot.safetensors"
MULTIVIEW_UNET = "pixal3d_multiview_int8_convrot.safetensors"
ASSETS = {
    "Comfy-Org/Pixal3D": ("f37641be376725d324c56626007cc477f1249a69", (
        f"diffusion_models/{SINGLE_UNET}",
        "vae/trellis_2_shape_vae_bf16.safetensors", "vae/trellis_2_texture_vae_bf16.safetensors",
        "clip_vision/dino_v3_L_naf_fp32.safetensors")),
    "Comfy-Org/MoGe": ("1484985258ba7ef45c314144fcf0e90924ffbf44", (
        "geometry_estimation/moge_2_vitl_normal_fp16.safetensors",)),
    "Comfy-Org/BiRefNet": ("884af709e9b795d89dafbf97f29c8d6a2386f5c6", (
        "background_removal/birefnet.safetensors",)),
}


MESH_DIGESTS = {
    MULTIVIEW_UNET: (5584555824, "6b1eb3328930d921d3b57508d9c46cceec1c174dcedeebc14f176ab67d49f477"),
    "pixal3d_int8_convrot.safetensors": (5584555824, "4621eac3b715484f79303c7152af641fe0b2b14f4d0e3d394fd6922d00f955ec"),
    "trellis_2_shape_vae_bf16.safetensors": (1095844024, "de0cb4949a76c59ee5c091a995a69bcc8c51d5aeda939f0c641a50d2a72341f4"),
    "trellis_2_texture_vae_bf16.safetensors": (948461364, "714e5ebf094a610e12a8e3b5175c18a62f37f6ea4218acb6073644456b73ab0e"),
    "dino_v3_L_naf_fp32.safetensors": (1215214176, "4ad2ec4e0879a5b5b04cd97325cc37da954a7b6edca5170b86510f17f2b2290f"),
    "moge_2_vitl_normal_fp16.safetensors": (661859924, "cb1a692d03235671e959e81360d7b4d9f44aefadb1f852d6ca6aa17799d5e31f"),
    "birefnet.safetensors": (444473596, "9ab37426bf4de0567af6b5d21b16151357149139362e6e8992021b8ce356a154"),
}


def workflow(filename, seed, *, alpha=False, first_camera="front", additional_views=(),
             compact=False, quality="standard"):
    # Native Comfy-Org Pixal3D template, with unused switches and previews removed.
    graph = {}
    high = quality == "high"
    draft = quality == "draft"
    if draft:
        solid_resolution, face_budget, size = (256, 32000, 512) if compact else (320, 48000, 1024)
    elif high:
        solid_resolution, face_budget, size = (640, 240000, 2048) if compact else (1024, 550000, 4096)
    else:
        solid_resolution, face_budget, size = (384, 85000, 1024) if compact else (512, 160000, 2048)

    def node(name, kind, **inputs):
        graph[name] = {"class_type": kind, "inputs": inputs}
        return [name, 0]

    def sample(name, model, conditions, latent, steps, cfg, scheduler="normal"):
        return node(name, "KSampler", model=model, positive=conditions,
                    negative=[conditions[0], 1], latent_image=latent, seed=seed,
                    steps=steps, cfg=cfg, sampler_name="euler", scheduler=scheduler, denoise=1.0)

    views = [(first_camera, filename, alpha), *additional_views]
    cameras = [camera for camera, _, _ in views]
    if len(set(cameras)) != len(cameras) or set(cameras).difference(VIEW_ORDER):
        raise ValueError("As vistas devem ser unicas: front, back, right, left.")
    multi = len(views) > 1
    input_size = 1536 if high and not compact and not multi else 1024
    framed = {}
    for camera, source, has_alpha in views:
        suffix = f"_{camera}" if multi else ""
        image = node("input" + suffix, "LoadImage", image=source)
        if multi:
            framed[camera] = image  # Already registered RGB, on black.
            continue
        if has_alpha:
            mask = node("mask" + suffix, "InvertMask", mask=[image[0], 1])
        else:
            if "bg" not in graph:
                node("bg", "LoadBackgroundRemovalModel", bg_removal_name="birefnet.safetensors")
            mask = node("mask" + suffix, "RemoveBackground", bg_removal_model=["bg", 0], image=image)
        framed[camera] = node("crop" + suffix, "ImageCropToMask", images=image, masks=mask,
                              width=input_size, height=input_size, pad_factor=1.1, grow_mask=0, background="#000000")
    clip = node("clip", "CLIPVisionLoader", clip_name="dino_v3_L_naf_fp32.safetensors")
    if multi:
        cond = node("cond", "Pixal3DMultiViewConditioning", clip_vision_model=clip, fov=20.0,
                    **{_ORBIT_INPUT[side]: image for side, image in framed.items()})
    else:
        moge = node("moge", "LoadMoGeModel", model_name="moge_2_vitl_normal_fp16.safetensors")
        depth = node("depth", "MoGeInference", moge_model=moge, image=framed[first_camera], resolution_level=9,
                     fov_x_degrees=0.0, batch_size=1, force_projection=True, apply_mask=True, refine_steps=3)
        fov = node("fov", "MoGeGeometryToFOV", moge_geometry=depth, axis="horizontal", unit="degrees")
        cond = node("cond", "Pixal3DConditioning", clip_vision_model=clip, image=framed[first_camera], camera_angle_x=fov)
    unet = node("unet", "UNETLoader", unet_name=MULTIVIEW_UNET if multi else SINGLE_UNET, weight_dtype="default")
    vae = node("vae", "VAELoader", vae_name="trellis_2_shape_vae_bf16.safetensors")
    texture_vae = node("texture_vae", "VAELoader", vae_name="trellis_2_texture_vae_bf16.safetensors")
    structure_cfg = node("structure_cfg", "CFGOverride", model=unet, cfg=1.0, start_percent=.667, end_percent=1.0)
    structure_rescale = node("structure_rescale", "RescaleCFG", model=structure_cfg, multiplier=.7)
    structure_model = node("structure_model", "ModelSamplingSD3", model=structure_rescale, shift=5.0)
    empty = node("empty", "EmptyTrellis2LatentStructure", batch_size=1)
    structure = sample("structure", structure_model, cond, empty, 8 if draft else 12, 7.5)
    voxel = node("voxel", "VaeDecodeStructureTrellis2", samples=structure, vae=vae, resolution="32")
    shape = node("shape", "Trellis2ShapeStage", positive=cond, negative=["cond", 1], voxel=voxel)
    shape_cfg = node("shape_cfg", "CFGOverride", model=unet, cfg=1.0, start_percent=.769, end_percent=1.0)
    shape_model = node("shape_model", "RescaleCFG", model=shape_cfg, multiplier=.5)
    coarse = sample("coarse", shape_model, shape, ["shape", 2], 10 if draft else 20, 7.5)
    refine = node("refine", "Trellis2UpsampleStage", positive=shape, negative=["shape", 1],
                  shape_latent=coarse, vae=vae, target_resolution=1792 if high and not compact else
                  1024 if draft or (compact and not high) else 1536)
    refined = sample("refined", shape_model, refine, ["refine", 2], 6 if draft else 16 if high and not compact else 12, 7.5, "simple")
    mesh = node("mesh", "VaeDecodeShapeTrellis", samples=refined, vae=vae)
    tex = node("tex", "Trellis2TextureStage", positive=refine, negative=["refine", 1], shape_latent=refined)
    tex_latent = sample("tex_latent", unet, tex, ["tex", 2], 6 if draft else 12, 1.0)
    colors = node("colors", "VaeDecodeTextureTrellis", samples=tex_latent, vae=texture_vae,
                  shape_subdivides=["mesh", 1])
    solid = node("solid", "RemeshMesh", mesh=mesh, resolution=solid_resolution, sign_mode="solid",
                 band=1.0, project_back=0.0, fix_poles=False, smooth_iters=0,
                 drop_small_components=.01, precluster_max_verts=20_000_000,
                 **{"sign_mode.fill": 20.0, "sign_mode.qef": False})
    reduced = node("reduced", "DecimateMesh", mesh=solid, target_face_count=face_budget,
                   placement_mode="midpoint")
    smooth = node("smooth", "MeshSmoothNormals", mesh=reduced, crease_angle=180.0)
    uv = node("uv", "UnwrapMesh", mesh=smooth, segmenter="pec", resolution=size, padding=2, weld_distance=.0002)
    bake = node("bake", "BakeTextureFromVoxel", mesh=uv, voxel_colors=colors, texture_size=size, reference_mesh=mesh)
    material = node("material", "ApplyTextureToMesh", mesh=uv, base_color=bake,
                    metallic=["bake", 1], roughness=["bake", 2])
    node("export", "SaveGLB", mesh=material, filename_prefix="neve-3d")
    return graph


def prepare_image(reference: str, user_id: str, destination: Path) -> bool:
    if not (reference.startswith("data:image/") or _file_id_from_image_reference(reference)):
        raise ValueError("Anexe uma imagem do seu dispositivo.")
    with Image.open(io.BytesIO(_read_image_reference_bytes(reference, user_id))) as source:
        image = ImageOps.exif_transpose(source).convert("RGBA")
        image.thumbnail((1536, 1536), Image.Resampling.LANCZOS)
        alpha = image.getchannel("A").getextrema()[0] < 255
        (image if alpha else image.convert("RGB")).save(destination)
        return alpha


def _mask_prompt(views, prefix):
    graph = {}
    for side, name, alpha in views:
        if alpha:
            continue
        graph["bg"] = {"class_type": "LoadBackgroundRemovalModel", "inputs": {"bg_removal_name": "birefnet.safetensors"}}
        graph[side] = {"class_type": "LoadImage", "inputs": {"image": name}}
        graph["mask_" + side] = {"class_type": "RemoveBackground", "inputs": {"bg_removal_model": ["bg", 0], "image": [side, 0]}}
        graph["gray_" + side] = {"class_type": "MaskToImage", "inputs": {"mask": ["mask_" + side, 0]}}
        graph["save_" + side] = {"class_type": "SaveImage", "inputs": {"images": ["gray_" + side, 0], "filename_prefix": prefix + side}}
    return graph


def _register_views(job, views, prefix):
    """Frame a level orbit without normalizing the width of each silhouette."""
    layers = []
    for side, name, alpha in views:
        with Image.open(job / name) as raw:
            image = raw.convert("RGB")
            if alpha:
                mask = raw.getchannel("A")
            else:
                mask_path, = job.glob(f"{prefix}{side}_*.png")
                with Image.open(mask_path) as generated:
                    mask = generated.convert("L")
                if mask.size != image.size:
                    mask = mask.resize(image.size, Image.Resampling.BILINEAR)
        box = mask.point(lambda a: 255 if a >= 64 else 0).getbbox() or mask.getbbox()
        if box is None:
            raise ValueError(f"Vista sem objeto visivel: {side}")
        layers.append((side, Image.composite(image, Image.new("RGB", image.size), mask), box))

    # For an already registered turntable, preserve camera-relative offsets,
    # including asymmetric silhouettes. Compare in units of frame height so
    # resolution alone cannot change the decision.
    bands = [(box[1]/im.height, box[3]/im.height) for _, im, box in layers]
    tolerance = .05 * max(end-start for start, end in bands)
    registered = (max(im.width/im.height for _, im, _ in layers) - min(im.width/im.height for _, im, _ in layers) < .005
                  and all(max(edges)-min(edges) <= tolerance for edges in zip(*bands)))
    dx = dy = 0
    if registered:
        # Opposite views mirror lateral offsets around the orbit axis. Recenter
        # their common padding, not each asymmetric silhouette independently.
        offsets = {s: ((b[0]+b[2])/2-im.width/2)/im.height for s, im, b in layers}
        axes = [(offsets[a]+offsets[b])/2 for a, b in (("front","back"), ("right","left"))
                if a in offsets and b in offsets]
        dx = sum(axes)/len(axes) if axes else 0
        dy = (min(start for start, _ in bands) + max(end for _, end in bands) - 1)/2
        dx = dx if abs(dx) > .02 else 0
        dy = dy if abs(dy) > .02 else 0
    transforms = []
    extent = 0
    for _, image, (x0, y0, x1, y1) in layers:
        if registered:
            cx, cy, unit = image.width / 2 + dx*image.height, (.5+dy)*image.height, image.height
        else:
            # Cropped photos don't have a common pixel origin or zoom. Match
            # upright height (invariant under yaw), retaining each width/height.
            cx, cy, unit = (x0+x1)/2, (y0+y1)/2, y1-y0
        transforms.append((cx, cy, unit))
        extent = max(extent, 2 * max(cx-x0, x1-cx, cy-y0, y1-cy) / unit)
    result = []
    for (side, image, _), (cx, cy, unit) in zip(layers, transforms):
        span = extent * 1.1 * unit
        step = span / 1024
        frame = image.transform((1024, 1024), Image.Transform.AFFINE,
                                (step, 0, cx-span/2, 0, step, cy-span/2), Image.Resampling.BICUBIC)
        name = f"rig-{side}.png"
        frame.save(job / name)
        result.append((side, name, False))
    return result


async def _execute_graph(graph, client, stream, stages, progress):
    response = await client.post("/prompt", json={"prompt": graph, "client_id": "neve-3d"})
    if response.is_error or response.json().get("node_errors"):
        raise RuntimeError(f"Workflow Pixal3D: {response.text[:1800]}")
    prompt_id = response.json()["prompt_id"]
    async with asyncio.timeout(900):
        async for event in stream:
            if event.type != aiohttp.WSMsgType.TEXT:
                continue
            message = event.json()
            data = message.get("data", {})
            if data.get("prompt_id") != prompt_id:
                continue
            kind = message.get("type")
            if kind in ("execution_error", "execution_interrupted"):
                raise RuntimeError(f"{data.get('exception_type') or 'Pixal3D'}: {data.get('exception_message') or kind}")
            if kind == "execution_success" or (kind == "executing" and data.get("node", "") is None):
                return
            if kind == "executing" and data.get("node") in stages:
                await progress(stages[data["node"]])
    raise RuntimeError("Pixal3D encerrou antes de concluir o processamento.")


class MeshRuntime(fast.NeveImage2SRuntime):
    async def prepare(self, progress, *, multiview=False):
        if os.name != "nt":
            raise RuntimeError("Criar 3D requer Windows com GPU NVIDIA nesta instalacao.")
        await fast.neve_image_2s_runtime._install(progress)
        await progress(10)
        for repo, (revision, files) in ASSETS.items():
            if multiview and repo == "Comfy-Org/MoGe":
                continue
            for filename in files:
                if multiview and filename == f"diffusion_models/{SINGLE_UNET}":
                    filename = f"diffusion_models/{MULTIVIEW_UNET}"
                await asyncio.to_thread(ensure_pinned_asset, ROOT / "models", filename,
                                        *MESH_DIGESTS[Path(filename).name], [(repo, revision)])
        await progress(21)

    def _comfy_command(self):
        return [str(fast._python()), str(fast.COMFY_DIR / "main.py"), "--listen", "127.0.0.1",
                "--port", str(self._port), "--base-directory", str(ROOT), "--input-directory",
                str(self.job), "--output-directory", str(self.job), "--temp-directory",
                str(self.job / "temp"), "--user-directory", str(self.job / "user"),
                "--disable-all-custom-nodes", "--disable-auto-launch", "--disable-metadata",
                "--preview-method", "none", "--reserve-vram", "1.0"]

    async def generate(self, job: Path, alpha: bool, progress, *, first_camera="front", additional_views=(),
                       compact=False, quality="standard", seed=None):
        self.job = job
        (job / "user").mkdir(exist_ok=True)
        (job / "temp").mkdir(exist_ok=True)
        if seed is None:
            seed = random.getrandbits(63)
        views = [(first_camera, "reference.png", alpha), *additional_views]
        sides = [side for side, _, _ in views]
        if len(set(sides)) != len(sides) or set(sides).difference(VIEW_ORDER):
            raise ValueError("As vistas devem ser unicas: front, back, right, left.")
        stages = {"structure": 28, "coarse": 40, "refined": 56, "tex_latent": 69,
                  "solid": 80, "uv": 87, "bake": 92, "export": 98}
        try:
            base = await self._start(progress)
            async with aiohttp.ClientSession() as events, httpx.AsyncClient(base_url=base, timeout=30) as client:
                async with events.ws_connect(base.replace("http://", "ws://") + "/ws?clientId=neve-3d") as stream:
                    if additional_views:
                        prefix = f"seg-{os.urandom(6).hex()}-"
                        masks = _mask_prompt(views, prefix)
                        if masks:
                            await _execute_graph(masks, client, stream, {}, progress)
                        views = await asyncio.to_thread(_register_views, job, views, prefix)
                    side, name, alpha = views[0]
                    graph = workflow(name, seed, alpha=alpha, first_camera=side, additional_views=views[1:],
                                     compact=compact, quality=quality)
                    await _execute_graph(graph, client, stream, stages, progress)
            paths = list(job.glob("neve-3d_*.glb"))
            if len(paths) != 1:
                raise RuntimeError("Pixal3D nao retornou uma malha GLB.")
            with paths[0].open("rb") as result:
                if result.read(4) != b"glTF":
                    raise RuntimeError("GLB invalido.")
            return paths[0]
        finally:
            await self._stop()


mesh_runtime = MeshRuntime()

router = APIRouter()
export_slot = asyncio.Semaphore(1)
EXPORT_RUNTIME = ROOT / "export"
EXPORT_SCRIPT = Path(__file__).resolve().parents[1] / "utils" / "mesh_export_worker.py"


async def export_python(format, flat_base=False):
    executable = EXPORT_RUNTIME / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    digital = format in {"obj", "fbx", "blend"}
    marker = EXPORT_RUNTIME / ("blender-4.5.10.ready" if digital else
                               "print-flat-manifold-3.5.5.ready" if flat_base else "print-export-v3.ready")
    if executable.is_file() and marker.is_file():
        return executable
    if not executable.is_file():
        await mesh_runtime._command([sys.executable, "-m", "venv", str(EXPORT_RUNTIME)])
    packages = ["bpy==4.5.10"] if digital else [
        "trimesh==4.12.2", "scipy==1.15.3", "networkx==3.6.1", "point-cloud-utils==0.34.0",
    ]
    install = [str(executable), "-m", "pip", "install", "numpy==1.26.4", *packages]
    if digital:
        await mesh_runtime._command(install)
    else:
        try:
            await mesh_runtime._command([*install, "manifold3d==3.5.5"])
        except RuntimeError:
            if flat_base:
                raise
            await mesh_runtime._command(install)
        else:
            (EXPORT_RUNTIME / "print-flat-manifold-3.5.5.ready").touch()
        (EXPORT_RUNTIME / "print-export-v3.ready").touch()
    marker.touch()
    return executable


@router.get("/{file_id}/export/{format}")
async def export(file_id: str, format: str, height_mm: float = Query(100, ge=5, le=10000),
                 flat_base: bool = False,
                 user=Depends(get_verified_user)):
    from neveai.models.files import Files
    from neveai.storage.provider import Storage

    formats = {"3mf": ("3mf", "model/3mf"), "stl": ("stl", "model/stl"),
               "obj": ("zip", "application/zip"), "fbx": ("fbx", "application/octet-stream"),
               "blend": ("blend", "application/octet-stream")}
    if format not in formats:
        raise HTTPException(400, "Formato de exportacao invalido.")
    record = await asyncio.to_thread(Files.get_file_by_id_and_user_id, file_id, user.id)
    if not record or (record.meta or {}).get("data", {}).get("source") != "neve-model3d":
        raise HTTPException(404, "Modelo 3D nao encontrado.")
    source = Path(await asyncio.to_thread(Storage.get_file, record.path)).resolve()
    if not source.is_file():
        raise HTTPException(404, "Arquivo GLB nao encontrado.")
    extension, mime = formats[format]
    directory = tempfile.TemporaryDirectory(prefix="neve-mesh-export-")
    try:
        async with export_slot:
            flat_base = flat_base and format in ("3mf", "stl")
            executable = await export_python(format, flat_base)
            output = Path(directory.name) / f"modelo.{extension}"
            process = await asyncio.create_subprocess_exec(
                str(executable), str(EXPORT_SCRIPT), str(source), str(output), format,
                str(height_mm), *(["--flat-base"] if flat_base else []),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                **fast._process_kwargs())
            try:
                raw, _ = await asyncio.wait_for(process.communicate(), 180)
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
            if process.returncode == 2:
                if b"INVALID_MESH:Flat base" in raw:
                    raise HTTPException(422, "flat_base_failed")
                raise HTTPException(422, "A malha nao forma um volume fechado para impressao.")
            if process.returncode or not output.is_file() or not output.stat().st_size:
                raise RuntimeError(raw.decode("utf-8", errors="replace")[-1500:])
        headers = {}
        if format in ("3mf", "stl"):
            line = next((line[11:] for line in raw.splitlines() if line.startswith(b"NEVE_PRINT:")), b"{}")
            checks = json.loads(line)
            if "bed_contact_mm2" in checks:
                headers["X-Neve-Bed-Contact-MM2"] = str(round(checks["bed_contact_mm2"], 4))
            if checks.get("off_balance"):
                headers["X-Neve-Print-Balance"] = "outside"
            headers["X-Neve-Print-Parts"] = str(int(checks.get("components", 0)))
            headers["X-Neve-Print-Wall"] = "unknown" if not checks or checks.get("unavailable") else "thin" if checks.get("thin") else "ok"
        return FileResponse(output, headers=headers, media_type=mime, filename=f"{Path(record.filename).stem}.{extension}",
                            background=BackgroundTask(directory.cleanup))
    except BaseException:
        directory.cleanup()
        raise
