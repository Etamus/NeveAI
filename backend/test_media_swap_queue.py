"""Exercise admission and the llama manager without a server, downloads or GPU."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from neveai.routers import llamacpp, music_generation
from neveai.utils import model_availability
from neveai.utils.chat_hardware import Admission, classify
from neveai.utils.media_standby import media_model_standby


@pytest.fixture
def manager(tmp_path, monkeypatch):
    model = llamacpp.LocalModelManager()
    for name in ("test.gguf", "other.gguf"):
        (tmp_path / name).touch()
    monkeypatch.setattr(llamacpp, "model_manager", model)
    monkeypatch.setattr(llamacpp, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(llamacpp, "MMPROJ_DIR", tmp_path / "encoders")
    monkeypatch.setattr(llamacpp, "preferred_vulkan_device", Mock(return_value=None))
    monkeypatch.setattr(llamacpp, "plan_auto_context", Mock(return_value=(8192, 17)))
    props = SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                            json=lambda: {"total_slots": 4, "default_generation_settings": {"n_ctx": 8192}})
    monkeypatch.setattr(llamacpp, "_get_http_client", lambda port: SimpleNamespace(get=AsyncMock(return_value=props)))
    monkeypatch.setattr(model_availability, "model_session_changed", Mock())
    model._next_free_port = lambda: 1
    model._is_process_alive = lambda mid: mid in model._loaded
    model._start_server = AsyncMock()
    model._kill_server = AsyncMock()
    return model


def profile(mid="local/test", ctx=0):
    return llamacpp.chat_load_plan(mid, {"n_ctx": ctx, "cache_type": "q8_0", "mmproj_filename": ""})


@pytest.mark.parametrize("next_model,ctx,changed", [
    ("local/test", 0, False), ("local/test", 2048, True), ("local/other", 0, True),
])
def test_text_queued_behind_media_observes_finished_restore(manager, next_model, ctx, changed):
    async def run():
        admission = Admission(AsyncMock(return_value=(32 << 30, 1)))
        media = classify("neve-media/video_generation", False, {"video_generation": True}, [], [], None)
        plan, signature = profile()
        await llamacpp.prepare_chat_model("local/test", plan, signature)
        before = manager._loaded["local/test"].load_result()
        runtime_started, releasing, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def release():
            releasing.set()
            await finish.wait()

        async def active_media():
            async with admission.hold(media), media_model_standby(manager, release):
                runtime_started.set()
                await asyncio.Future()

        async def other_media():
            async with admission.hold(media):
                pytest.fail("cancelled waiter reached the runtime")

        target, wanted = profile(next_model, ctx)
        notify = AsyncMock()
        async def text():
            async with admission.hold(classify(next_model, True, {}, [], [], wanted)):
                assert manager._loaded["local/test"].load_result() == before
                assert manager._loaded["local/test"].chat_profile == signature
                assert manager._start_server.await_count == 2
                assert manager._loaded["local/test"].context_auto
                assert manager._loaded["local/test"].chat_slots == 4
                return await llamacpp.prepare_chat_model(next_model, target, wanted, notify)

        active = asyncio.create_task(active_media())
        await runtime_started.wait()
        queued = asyncio.create_task(other_media())
        following = asyncio.create_task(text())
        await asyncio.sleep(0)
        assert len(admission.waiters) == 2
        queued.cancel()
        with pytest.raises(asyncio.CancelledError):
            await queued
        assert not active.done() and not releasing.is_set()
        active.cancel()
        await releasing.wait()
        active.cancel()  # Stop again during cleanup.
        await asyncio.sleep(0)
        assert not following.done() and not manager._loaded
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await active
        assert await following is changed
        assert manager._start_server.await_count == (3 if changed else 2)
        assert [call.args[0] for call in notify.await_args_list] == (["start", "success"] if changed else [])
        assert manager._loaded[next_model].chat_profile == wanted
        assert not admission.active and not admission.waiters
    asyncio.run(asyncio.wait_for(run(), 5))


@pytest.mark.parametrize("free_mib,ram_mib,allowed", [
    (768, 2048, True), (64, 2048, False), (2048, 1024, False)
])
def test_admission_uses_actual_resident_slots_and_memory(manager, monkeypatch, free_mib, ram_mib, allowed):
    from neveai.utils import chat_hardware as hw

    async def run():
        plan, signature = profile()
        await llamacpp.prepare_chat_model("local/test", plan, signature)
        monkeypatch.setattr(hw.sys, "platform", "win32")
        monkeypatch.setattr(llamacpp, "_get_system_ram_info", lambda: {"free": ram_mib << 20})
        monkeypatch.setattr(llamacpp, "_get_vram_info_cached", AsyncMock(return_value={
            "gpus": [{"total": 8 << 30, "free": free_mib << 20}]
        }))
        admission = Admission(hw._capacity)
        work = classify("local/test", True, {}, [], [], signature)
        assert await admission.fits(work, [work] * 3) is allowed
        assert not await admission.fits(work, [work] * 4)
    asyncio.run(run())


@pytest.mark.parametrize("ctx,free_gib,expected", [(8192, 14, 16), (4096, 14, 8), (8192, 4, 0), (0, 14, 0)])
def test_shared_slots_keep_kv_unified_and_leave_headroom(monkeypatch, ctx, free_gib, expected):
    monkeypatch.delenv("LLAMA_ARG_N_PARALLEL", raising=False)
    monkeypatch.delenv("LLAMA_ARG_KV_UNIFIED", raising=False)
    monkeypatch.setattr(llamacpp, "_get_system_ram_info", lambda: {"free": free_gib << 30})
    args = asyncio.run(llamacpp._shared_slot_args(1 << 30, ctx, 0))
    assert args == (("--parallel", str(expected), "--kv-unified") if expected else ())


def test_cancel_when_another_chat_releases_in_the_same_tick():
    async def run():
        admission = Admission(AsyncMock(return_value=(8 << 30, 1)))
        work = classify("local/test", True, {}, [], [], None)
        first = await admission.acquire(work)
        waiter = asyncio.create_task(admission.acquire(work))
        await asyncio.sleep(0)
        admission.release(first)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert not admission.active and not admission.waiters and admission.blocked_head is None
    asyncio.run(asyncio.wait_for(run(), 3))


def test_telemetry_in_flight_does_not_report_false_waits():
    async def run():
        gate = asyncio.Event()
        async def capacity(work, busy):
            await gate.wait()
            return 8 << 30, 3
        admission = Admission(capacity)
        work = classify("local/test", True, {}, [], [], None)
        notices = [AsyncMock() for _ in range(4)]
        async with admission.hold(work):
            jobs = [asyncio.create_task(admission.acquire(work, on_wait=n)) for n in notices]
            await asyncio.sleep(0)
            assert not any(n.await_count for n in notices)
            gate.set()
            for job in jobs[:2]:
                await job
            while not notices[-1].await_count:
                await asyncio.sleep(0)
            assert [n.await_count for n in notices] == [0, 0, 1, 1]
            for job in jobs:
                admission.release(await job)
        assert not admission.waiters and not admission.active
    asyncio.run(asyncio.wait_for(run(), 3))


def test_manually_loaded_auto_profile_matches_after_standby(manager):
    async def run():
        plan, signature = profile()
        await manager.load_model(**{**plan, "mmproj_filename": None})
        before = manager._loaded["local/test"].load_result()
        manager.auto_detect_mmproj = Mock(side_effect=AssertionError("vision must remain off"))
        async with media_model_standby(manager, AsyncMock()):
            pass
        assert manager._loaded["local/test"].load_result() == before
        notify = AsyncMock()
        assert not await llamacpp.prepare_chat_model("local/test", plan, signature, notify)
        notify.assert_not_awaited()
        assert manager._start_server.await_count == 2
        llamacpp.plan_auto_context.assert_called_once()
        assert manager._loaded["local/test"].n_gpu_layers == 17
    asyncio.run(run())


@pytest.mark.parametrize("failure", ["unload", "restore"])
def test_swap_failure_reaches_caller(manager, failure):
    async def run():
        await manager.load_model(**profile()[0])
        if failure == "unload":
            manager._kill_server.side_effect = RuntimeError(failure)
        else:
            manager._start_server.side_effect = RuntimeError(failure)
        release = AsyncMock()
        generate = Mock()
        with pytest.raises(RuntimeError, match=failure):
            async with media_model_standby(manager, release):
                generate()
        if failure == "unload":
            generate.assert_not_called()
            release.assert_not_awaited()
            assert not manager._loaded["local/test"].unload_requested
        else:
            release.assert_awaited_once()
            assert not manager._loaded
    asyncio.run(run())


@pytest.mark.parametrize("phase", ["prepare", "start"])
def test_music_stop_only_swaps_after_assets_are_ready(manager, phase):
    async def run():
        await llamacpp.prepare_chat_model("local/test", *profile())
        runtime = music_generation.AceStepRuntime()
        runtime.ensure_installed = AsyncMock()
        runtime._detect_recommended_lm_model = AsyncMock(return_value="fake")
        runtime._ensure_generation_models = AsyncMock()
        runtime._start_server = AsyncMock()
        runtime._stop_server = AsyncMock()
        target = runtime._ensure_generation_models if phase == "prepare" else runtime._start_server
        target.side_effect = asyncio.CancelledError()
        with pytest.raises(asyncio.CancelledError):
            await runtime.generate("test", AsyncMock(), {})
        assert manager._start_server.await_count == (1 if phase == "prepare" else 2)
        assert runtime._stop_server.await_count == (0 if phase == "prepare" else 1)
        assert manager._loaded["local/test"].chat_profile == profile()[1]
    asyncio.run(run())


@pytest.mark.parametrize("phase", ["prepare", "generate"])
def test_stop_3d_then_submit_same_text_profile(manager, monkeypatch, tmp_path, phase):
    from neveai.routers import model3d_generation as mesh
    from neveai.utils import middleware
    runtime = SimpleNamespace(prepare=AsyncMock(), generate=AsyncMock(), _stop=AsyncMock())
    monkeypatch.setattr(mesh, "mesh_runtime", runtime)
    monkeypatch.setattr(mesh, "ROOT", tmp_path)
    monkeypatch.setattr(mesh, "prepare_image", Mock(return_value=True))
    monkeypatch.setattr(middleware, "_acquire_media_generation_slot", AsyncMock())
    unlock = Mock()
    monkeypatch.setattr(middleware, "_release_media_generation_slot", unlock)
    async def run():
        await llamacpp.prepare_chat_model("local/test", *profile())
        original = manager._loaded["local/test"]
        reached = asyncio.Event()
        async def wait(*a, **kw):
            reached.set()
            await asyncio.Future()
        getattr(runtime, phase).side_effect = wait
        config = SimpleNamespace(ENABLE_STABLE_DIFFUSION=True)
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=config)))
        turn = {"role": "user", "files": [{"type": "image", "id": "fixture"}]}
        task = asyncio.create_task(middleware.chat_model3d_handler(request, {"messages": [turn]},
            {"__metadata__": {}, "__event_emitter__": AsyncMock()}, SimpleNamespace(id="user", role="admin")))
        await reached.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        unlock.assert_called_once_with(True)
        notify = AsyncMock()
        assert not await llamacpp.prepare_chat_model("local/test", *profile(), notify)
        notify.assert_not_awaited()
        if phase == "prepare":
            assert manager._loaded["local/test"] is original
            manager._kill_server.assert_not_awaited()
            runtime.generate.assert_not_awaited()
            runtime._stop.assert_not_awaited()
        else:
            manager._kill_server.assert_awaited_once()
            assert manager._start_server.await_count == 2
            runtime._stop.assert_awaited_once()
    asyncio.run(asyncio.wait_for(run(), 5))


def test_direct_image_cancel_during_unload_restores_before_return(manager, monkeypatch):
    from neveai.routers import stable_diffusion as sd
    async def run():
        await llamacpp.prepare_chat_model("local/test", *profile())
        model = manager._loaded["local/test"]
        entered, finish = asyncio.Event(), asyncio.Event()
        async def slow_unload(model_id):
            entered.set()
            await finish.wait()
        manager._kill_server.side_effect = slow_unload
        pipeline = SimpleNamespace(run=AsyncMock(), unload=AsyncMock())
        monkeypatch.setattr(sd, "_sd_pipeline", pipeline)
        config = SimpleNamespace(STABLE_DIFFUSION_MODEL="fixture", STABLE_DIFFUSION_WIDTH=512,
            STABLE_DIFFUSION_HEIGHT=512, STABLE_DIFFUSION_STEPS=8, STABLE_DIFFUSION_GUIDANCE_SCALE=1)
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=config)))
        task = asyncio.create_task(sd._generate_image(request, sd.GenerateForm(prompt="image"), None))
        await entered.wait()
        assert not llamacpp.chat_profile_is_ready("local/test", model.chat_profile)
        task.cancel()
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        pipeline.run.assert_not_awaited()
        pipeline.unload.assert_awaited_once()
        assert manager._loaded["local/test"] is not model
        assert manager._loaded["local/test"].chat_profile == model.chat_profile
    asyncio.run(asyncio.wait_for(run(), 5))


def test_direct_image_holds_catalog_lock_only_while_admitted(monkeypatch):
    from neveai.routers import stable_diffusion as sd
    from neveai.utils import chat_hardware as hw
    async def run():
        admission = Admission(AsyncMock(return_value=(32 << 30, 1)))
        lock = asyncio.Lock()
        monkeypatch.setattr(hw, "chat_hardware", admission)
        monkeypatch.setattr(model_availability, "media_gpu_lock", lock)
        monkeypatch.setattr(sd, "has_permission", lambda *a: True)
        config = SimpleNamespace(ENABLE_STABLE_DIFFUSION=True, USER_PERMISSIONS={})
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=config)),
                                  is_disconnected=AsyncMock(return_value=False))
        entered = asyncio.Event()
        async def render(*args):
            assert lock.locked()
            entered.set()
            await asyncio.Future()
        monkeypatch.setattr(sd, "_generate_image", render)
        active = asyncio.create_task(sd.generate_image(request, None, SimpleNamespace(id="user")))
        await entered.wait()
        active.cancel()
        with pytest.raises(asyncio.CancelledError):
            await active
        assert not lock.locked() and not admission.active
    asyncio.run(asyncio.wait_for(run(), 5))


@pytest.mark.parametrize("ambiguous", [False, True])
def test_unscoped_music_cancel_preserves_single_worker_only(monkeypatch, ambiguous):
    from neveai.utils.chat_hardware import chat_hardware
    monkeypatch.setattr(chat_hardware, "waiters", ["queued"] if ambiguous else [])
    cancel = AsyncMock()
    monkeypatch.setattr(music_generation.ace_step_runtime, "cancel", cancel)
    monkeypatch.setattr(music_generation, "has_permission", lambda *a: True)
    config = SimpleNamespace(USER_PERMISSIONS={})
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=config)))
    if not ambiguous:
        assert asyncio.run(music_generation.cancel_music_generation(request, SimpleNamespace(id="user"))) == {"success": True}
        cancel.assert_awaited_once()
        return
    with pytest.raises(HTTPException) as exc:
        asyncio.run(music_generation.cancel_music_generation(request, SimpleNamespace(id="user")))
    assert exc.value.status_code == 409
    cancel.assert_not_awaited()


def test_manual_load_refuses_another_model_then_allows_it_after_generation(monkeypatch):
    from neveai.utils import chat_hardware as hw
    admission = Admission(AsyncMock(return_value=(16 * hw.GIB, 1)))
    monkeypatch.setattr(hw, "chat_hardware", admission)
    loader = AsyncMock(return_value={"id": "local/second"})
    monkeypatch.setattr(llamacpp.model_manager, "load_model", loader)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    target = llamacpp.LoadModelRequest(filename="second.gguf")
    async def run():
        async with admission.hold(classify("local/first", True, {}, None, [], None)):
            with pytest.raises(HTTPException) as denied:
                await asyncio.wait_for(llamacpp.load_model(target, request), 1)
            assert denied.value.status_code == 409
            loader.assert_not_awaited()
            assert not admission.waiters
        assert await llamacpp.load_model(target, request) == {"id": "local/second"}
        loader.assert_awaited_once()
    asyncio.run(run())


def test_still_running_llama_server_remains_tracked(monkeypatch):
    model = llamacpp.LocalModelManager()
    proc = SimpleNamespace(pid=1, poll=lambda: None, send_signal=Mock(side_effect=OSError("busy")))
    model._processes["local/test"] = proc
    monkeypatch.setattr(llamacpp, "sys", SimpleNamespace(platform="linux"))
    with pytest.raises(RuntimeError, match="did not stop"):
        asyncio.run(model._kill_server("local/test"))
    assert model._processes["local/test"] is proc


@pytest.mark.parametrize("quality", ["fast", "official"])
def test_stop_during_image_worker_exit_waits_for_process(quality):
    from neveai.routers.image_fast_generation import NeveImage2SRuntime
    from neveai.routers.image_quality_generation import NeveImage21Runtime

    async def run():
        runtime = NeveImage2SRuntime() if quality == "fast" else NeveImage21Runtime()
        waiting, exited = asyncio.Event(), asyncio.Event()
        async def wait():
            waiting.set()
            await exited.wait()
        proc = SimpleNamespace(returncode=None, terminate=Mock(), wait=wait)
        runtime._process = proc
        task = asyncio.create_task(runtime._stop())
        await waiting.wait()
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        exited.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        proc.terminate.assert_called_once()
    asyncio.run(asyncio.wait_for(run(), 5))


def test_stop_already_requested_at_standby_boundary_does_not_unload(manager):
    async def run():
        await llamacpp.prepare_chat_model("local/test", *profile())
        release = AsyncMock()
        async def media():
            asyncio.current_task().cancel()
            async with media_model_standby(manager, release):
                pytest.fail("pending cancellation started generation")
        with pytest.raises(asyncio.CancelledError):
            await asyncio.create_task(media())
        release.assert_not_awaited()
        manager._kill_server.assert_not_awaited()
        assert manager._start_server.await_count == 1
    asyncio.run(run())
