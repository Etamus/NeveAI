import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from neveai.routers import model3d_generation as mesh
from neveai.utils import middleware


def refs(files, messages=()):
    return middleware._model3d_references(messages, {"files": files}, mesh.VIEW_ORDER)


def attachment(ref, **fields):
    return {"type": "image", "url": ref, **fields}


def test_camera_contract_and_current_turn():
    files = [attachment(str(i)) for i in range(4)]
    assert refs(files) == [("front", "0"), ("back", "1"), ("right", "2"), ("left", "3")]
    assert refs(files[:2]) == [("front", "0"), ("back", "1")]
    assert refs([attachment("a", model3d_view="left"), attachment("b", model3d_view="back")]) == [
        ("left", "a"), ("back", "b")]
    messages = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": s}} for s in ("z", "a")]}]
    assert middleware._model3d_references(messages, None, mesh.VIEW_ORDER) == [("front", "z"), ("back", "a")]
    assert refs(files[:1], messages) == [("front", "0")]
    with pytest.raises(ValueError):
        refs([], [*messages, {"role": "user", "content": "new turn"}])


def test_image_url_parts_bind_by_label_without_parent_files():
    parts = [{"type": "image_url", "model3d_view": side, "image_url": {"url": name}}
             for side, name in [("left", "a"), ("front", "b")]]
    current = {"id": "turn", "role": "user", "content": parts}
    for parent in (None, {"id": "turn", "content": "same turn"}, current):
        assert middleware._model3d_references([current], parent, mesh.VIEW_ORDER) == [("left", "a"), ("front", "b")]
    with pytest.raises(ValueError):
        middleware._model3d_references([current], {"id": "other-turn"}, mesh.VIEW_ORDER)
    parts[0]["model3d_view"] = "front"
    with pytest.raises(ValueError):
        middleware._model3d_references([current], None, mesh.VIEW_ORDER)
    del parts[0]["model3d_view"]
    with pytest.raises(ValueError):
        middleware._model3d_references([current], None, mesh.VIEW_ORDER)


@pytest.mark.parametrize("files", [
    [], [attachment(str(i)) for i in range(5)], [{"type": "file", "url": "doc"}],
    [attachment("ok"), attachment("")], [attachment("a", model3d_view="top")],
    [attachment("a", model3d_view="back"), attachment("b")],
    [attachment("a", model3d_view="back"), attachment("b", model3d_view="back")],
    [attachment("/api/v1/files/a/content"), attachment("a")],
])
def test_invalid_slots_fail_closed(files):
    with pytest.raises(ValueError):
        refs(files)


@pytest.mark.parametrize("count", [2, 3, 4])
@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("quality", ["draft", "standard", "high"])
def test_named_rig_and_checkpoint(count, compact, quality):
    views = [(s, f"rig-{s}.png", False) for s in mesh.VIEW_ORDER[:count]]
    g = mesh.workflow(views[0][1], 17, additional_views=views[1:], compact=compact, quality=quality)
    assert g["unet"]["inputs"]["unet_name"] == mesh.MULTIVIEW_UNET
    assert g["cond"]["class_type"] == "Pixal3DMultiViewConditioning"
    native = {"front": "front", "back": "back", "right": "left", "left": "right"}
    inputs = g["cond"]["inputs"]
    assert set(inputs) == {"clip_vision_model", "fov", *(native[s] for s, _, _ in views)}
    assert inputs["fov"] == 20 and "bg" not in g and "moge" not in g
    for side, name, _ in views:
        assert g[inputs[native[side]][0]] == {"class_type": "LoadImage", "inputs": {"image": name}}
    assert g["structure"]["inputs"]["positive"] == g["shape"]["inputs"]["positive"] == ["cond", 0]
    assert g["tex"]["inputs"]["positive"] == ["refine", 0]
    assert g["empty"]["inputs"]["batch_size"] == 1


def test_explicit_camera_gaps_do_not_slide():
    g = mesh.workflow("l.png", 1, first_camera="left", additional_views=[("front", "f.png", True)])
    assert g["input_left"]["inputs"]["image"] == "l.png"
    assert g["input_front"]["inputs"]["image"] == "f.png"
    assert set(g["cond"]["inputs"]) == {"right", "front", "clip_vision_model", "fov"}
    assert g["cond"]["inputs"]["right"] == ["input_left", 0]


@pytest.mark.parametrize("count", [2, 3, 4])
@pytest.mark.parametrize("source", ["alpha", "mask", "mixed"])
@pytest.mark.parametrize("rig", ["square", "rectangle", "cropped"])
def test_registered_pixels_keep_aspect_and_zoom(tmp_path, count, source, rig):
    # A wide front and narrow side of the same asymmetric object. Its left
    # marker must not be flipped, nor can padding/cropping determine its scale.
    dims = [(240, 240)]*4 if rig == "square" else [(260, 160)]*4
    if rig == "cropped":
        dims = [(200, 140), (400, 280), (195, 340), (157, 175)]
    views = []
    for i, side in enumerate(mesh.VIEW_ORDER[:count]):
        alpha = source == "alpha" or source == "mixed" and i % 2 == 1
        w, h = dims[i]
        scale = (2 if i == 1 else 1) if rig == "cropped" else 1
        width = (150 if i < 2 else 40) * scale
        height = 60 * scale
        x, y = (w-width)//2, (h-height)//2
        if rig == "cropped":
            x, y = x//2, y//2
        im = Image.new("RGBA", (w, h))
        im.paste((0,255,0,255), (x,y,x+width,y+height))
        im.paste((255,0,0,255), (x,y,x+width//5,y+height))
        if not alpha:
            im.getchannel("A").save(tmp_path / f"test-{side}_00001_.png")
            im = im.convert("RGB")
        im.save(tmp_path / f"{side}.png")
        views.append((side, f"{side}.png", alpha))
    graph = mesh._mask_prompt(views, "test-")
    assert {node for node in graph if node.startswith("save_")} == {"save_"+s for s, _, a in views if not a}
    output = mesh._register_views(tmp_path, list(reversed(views)), "test-")
    assert [s for s, _, _ in output] == [s for s, _, _ in reversed(views)]
    for s, name, _ in output:
        with Image.open(tmp_path / name) as frame:
            assert frame.size == (1024, 1024) and frame.mode == "RGB"
            x0, y0, x1, y1 = frame.point(lambda a: 255 if a > 100 else 0).getbbox()
            expected_width = 1024 / 1.1 * (1 if s in ("front", "back") else 40/150)
            assert x1-x0 == pytest.approx(expected_width, abs=4)
            assert y1-y0 == pytest.approx(1024 / 1.1 * 60/150, abs=4)
            assert frame.getpixel((x0+10, (y0+y1)//2))[0] > 200
            assert frame.getpixel((x1-10, (y0+y1)//2))[1] > 200


def test_empty_view_fails_instead_of_publishing_partial_model(tmp_path):
    Image.new("RGBA", (64,64)).save(tmp_path / "empty.png")
    with pytest.raises(ValueError, match="back"):
        mesh._register_views(tmp_path, [("back","empty.png",True)], "")


def test_calibrated_opposite_views_keep_mirrored_offsets(tmp_path):
    views = []
    for side, offset in zip(mesh.VIEW_ORDER, (12, -12, -7, 7)):
        im = Image.new("RGBA", (200, 200))
        im.paste("white", (60+offset, 30, 140+offset, 170))
        im.save(tmp_path / (side+".png"))
        views.append((side, side+".png", True))
    for side, name, _ in mesh._register_views(tmp_path, views, ""):
        with Image.open(tmp_path / name) as im:
            x0, _, x1, _ = im.getbbox()
        displacement = (x0+x1)/2-512
        expected = {"front":12, "back":-12, "right":-7, "left":7}[side]
        assert displacement == pytest.approx(expected*1024/(140*1.1), abs=1)


@pytest.mark.parametrize("multi", [True, False])
def test_prepare_verifies_only_required_weights(monkeypatch, multi):
    if mesh.os.name != "nt":
        pytest.skip("Pixal3D setup requires Windows")
    check = Mock()
    monkeypatch.setattr(mesh, "ensure_pinned_asset", check)
    monkeypatch.setattr(mesh.fast.neve_image_2s_runtime, "_install", AsyncMock())
    asyncio.run(mesh.mesh_runtime.prepare(AsyncMock(), multiview=multi))
    names = set()
    for call in check.call_args_list:
        _, name, size, digest, sources = call.args
        names.add(name)
        assert (size, digest) == mesh.MESH_DIGESTS[name.split("/")[-1]]
        assert all(len(revision) == 40 for _, revision in sources)
    assert ("diffusion_models/" + mesh.MULTIVIEW_UNET in names) == multi
    assert ("diffusion_models/" + mesh.SINGLE_UNET in names) != multi
    assert any(n.startswith("geometry_estimation/") for n in names) != multi


def test_dispatch_preserves_explicit_cameras_on_compact_retry(tmp_path, monkeypatch):
    @asynccontextmanager
    async def standby(*_):
        yield

    emit = AsyncMock()
    prepare = Mock(side_effect=[True, False])
    result = tmp_path / "generated.glb"
    result.write_bytes(b"glTF")
    runtime = SimpleNamespace(prepare=AsyncMock(), generate=AsyncMock(side_effect=[
        RuntimeError("CUDA out of memory"), result]), _stop=AsyncMock())
    upload = Mock(return_value=SimpleNamespace(id="stored"))
    monkeypatch.setattr(mesh, "ROOT", tmp_path)
    monkeypatch.setattr(mesh, "mesh_runtime", runtime)
    monkeypatch.setattr(mesh, "prepare_image", prepare)
    monkeypatch.setattr(middleware, "media_model_standby", standby)
    monkeypatch.setattr(middleware, "get_event_emitter", lambda _: emit)
    monkeypatch.setattr(middleware, "upload_file_handler", upload)
    monkeypatch.setattr(middleware, "_acquire_media_generation_slot", AsyncMock())
    monkeypatch.setattr(middleware, "_release_media_generation_slot", Mock())
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(
        ENABLE_STABLE_DIFFUSION=True)), url_path_for=lambda *a, **kw: "/output"))
    metadata = {"standalone_media": "model3d_generation", "parent_message": {"files": [
        attachment("r", model3d_view="right"), attachment("f", model3d_view="front")]}}
    form = {"features": {"model3d_generation": True, "model3d_quality": "high"}}
    asyncio.run(middleware.process_chat_payload(request, form, SimpleNamespace(role="admin", id="owner"), metadata, {}))
    assert metadata["skip_llm"]
    assert [call.args[:2] for call in prepare.call_args_list] == [("r", "owner"), ("f", "owner")]
    assert runtime.prepare.await_args.kwargs == {"multiview": True}
    normal, compact = runtime.generate.await_args_list
    assert normal.args[1] is True and normal.kwargs["first_camera"] == "right"
    assert normal.kwargs["additional_views"] == [("front", "reference-front.png", False)]
    assert compact.kwargs == {**normal.kwargs, "compact": True}
    assert upload.call_args.kwargs["metadata"]["model3d_views"] == ["right", "front"]
    assert emit.await_args_list[-2].args[0]["data"]["done"]


def test_unreadable_second_image_never_runs_first_view_alone(tmp_path, monkeypatch):
    runtime = SimpleNamespace(prepare=AsyncMock(), generate=AsyncMock())
    monkeypatch.setattr(mesh, "ROOT", tmp_path)
    monkeypatch.setattr(mesh, "mesh_runtime", runtime)
    monkeypatch.setattr(mesh, "prepare_image", Mock(side_effect=[True, ValueError("invalid image")]))
    monkeypatch.setattr(middleware, "_acquire_media_generation_slot", AsyncMock())
    release = Mock()
    monkeypatch.setattr(middleware, "_release_media_generation_slot", release)
    emit = AsyncMock()
    metadata = {"parent_message": {"files": [attachment("a"), attachment("b")]}}
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(ENABLE_STABLE_DIFFUSION=True))))
    asyncio.run(middleware.chat_model3d_handler(request, {}, {"__metadata__": metadata,
        "__event_emitter__": emit}, SimpleNamespace(role="admin", id="owner")))
    release.assert_called_once_with(True)
    runtime.prepare.assert_not_awaited()
    runtime.generate.assert_not_awaited()
    assert emit.await_args_list[-2].args[0]["data"]["error"]
