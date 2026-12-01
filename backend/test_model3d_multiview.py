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
@pytest.mark.parametrize("square", [False, True])
@pytest.mark.parametrize("compact", [False, True])
def test_native_named_inputs_shared_rig_and_checkpoint(count, square, compact):
    extra = [(side, f"{side}.png", False) for side in mesh.VIEW_ORDER[1:count]]
    g = mesh.workflow("one.png", 17, alpha=True, additional_views=extra, square_rig=square, compact=compact)
    assert g["unet"]["inputs"]["unet_name"] == "pixal3d_multiview_int8_convrot.safetensors"
    assert g["cond"]["class_type"] == "Pixal3DMultiViewConditioning"
    inputs = g["cond"]["inputs"]
    native = {"front": "front", "back": "back", "right": "left", "left": "right"}
    assert inputs["fov"] == 20 and set(inputs) == {"clip_vision_model", "fov", *[native[s] for s in mesh.VIEW_ORDER[:count]]}
    assert g["empty"]["inputs"]["batch_size"] == 1
    assert "moge" not in g
    for side, filename in zip(mesh.VIEW_ORDER[:count], ["one.png", *[v[1] for v in extra]]):
        frame = g[inputs[native[side]][0]]
        assert frame["class_type"] == ("ImageCompositeMasked" if square else "ImageCropToMask")
        image = frame["inputs"]["source" if square else "images"]
        mask = frame["inputs"]["mask" if square else "masks"]
        assert g[image[0]]["inputs"]["image"] == filename
        assert g[mask[0]]["class_type"] == ("InvertMask" if side == "front" else "RemoveBackground")
        if square:
            assert frame["inputs"]["destination"] == ["black", 0] and frame["inputs"]["resize_source"]
        else:
            assert frame["inputs"]["pad_factor"] == 1.1
    assert g["structure"]["inputs"]["positive"] == g["shape"]["inputs"]["positive"] == ["cond", 0]
    assert g["tex"]["inputs"]["positive"] == ["refine", 0]
    assert g["export"]["class_type"] == "SaveGLB"


def test_explicit_camera_gaps_do_not_slide():
    g = mesh.workflow("l.png", 1, first_camera="left", additional_views=[("front", "f.png", True)])
    assert g["input_left"]["inputs"]["image"] == "l.png"
    assert g["input_front"]["inputs"]["image"] == "f.png"
    assert set(g["cond"]["inputs"]) == {"right", "front", "clip_vision_model", "fov"}
    assert g["cond"]["inputs"]["right"] == ["crop_left", 0]


def test_square_framing_requires_all_views_square(tmp_path):
    for name, size in [("a.png", (16, 16)), ("b.png", (32, 32)), ("c.png", (16, 32))]:
        Image.new("RGB", size).save(tmp_path / name)
    assert mesh._rig_framing(tmp_path, ["a.png", "b.png"]) == (True, None)
    assert mesh._rig_framing(tmp_path, ["a.png", "b.png", "c.png"]) == (False, None)
    assert mesh._rig_framing(tmp_path, ["c.png", "c.png"]) == (False, (16, 32))


def test_rectangular_orbit_preserves_each_mask_and_uses_one_crop():
    g = mesh.workflow("front.png", 3, shared_frame=(1080, 1350),
                      additional_views=[(s, s + ".png", True) for s in ("back", "right", "left")])
    assert (g["black"]["inputs"]["width"], g["black"]["inputs"]["height"]) == (1080, 1350)
    for side in mesh.VIEW_ORDER:
        assert g["masked_" + side]["inputs"]["mask"] == ["mask_" + side, 0]
        assert not g["masked_" + side]["inputs"]["resize_source"]
        assert g["crop_" + side]["inputs"]["images"] == ["masked_" + side, 0]
        assert g["crop_" + side]["inputs"]["masks"] == ["union_left", 0]
    assert g["cond"]["inputs"]["left"] == ["crop_right", 0]
    assert g["cond"]["inputs"]["right"] == ["crop_left", 0]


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
