"""Admission control for a single desktop backend and its shared model runtime."""

import asyncio
import os
import sys
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from fastapi import HTTPException
from neveai.utils.model_availability import model_session_changed


GIB = 1024 ** 3
MIB = 1024 ** 2


class ModelSwitchConflict(HTTPException):
    def __init__(self):
        super().__init__(409, "Wait for the current generation to finish before loading another model.")


@dataclass(frozen=True)
class Work:
    # None: host-only. Empty string: exclusive runtime (media, reload or vision).
    # Otherwise only an identical resident model and load profile may share slots.
    runtime: tuple | str | None = ""
    ram: int = GIB
    threads: int = 1
    generating_model: str | None = None
    standalone_media: bool = False


class Admission:
    def __init__(self, capacity, media_changed=None):
        self.capacity = capacity
        self.media_changed = media_changed
        self.active = {}
        self.waiters = deque()
        self.blocked_head = None
        self.changed = None

    def wake(self):
        if self.changed is not None:
            self.changed.set()
            self.changed = None

    async def acquire(self, work, check=None, on_wait=None):
        ticket = object()
        self.waiters.append(ticket)
        try:
            while True:
                if check is not None:
                    await check()
                if self.changed is None:
                    self.changed = asyncio.Event()
                changed = self.changed
                if self.waiters[0] is ticket:
                    active = list(self.active.values())
                    if not active or await self.fits(work, active):
                        self.active[ticket] = work
                        if work.standalone_media and self.media_changed:
                            self.media_changed()
                        return ticket
                    # Followers may arrive during an asynchronous telemetry read.
                    # Report contention only once the head actually fails admission.
                    if self.blocked_head is not ticket:
                        self.blocked_head = ticket
                        if len(self.waiters) > 1:
                            self.wake()
                if on_wait is not None and self.blocked_head is self.waiters[0]:
                    await on_wait()
                    on_wait = None
                # Hardware telemetry can improve without a chat ending.
                if self.waiters[0] is ticket or check is not None:
                    try:
                        # Avoid a separate wait task racing external cancellation
                        # when another chat releases its slot in the same tick.
                        async with asyncio.timeout(0.5 if check else 2):
                            await changed.wait()
                    except asyncio.TimeoutError:
                        pass
                else:
                    await changed.wait()
        finally:
            if self.blocked_head is ticket:
                self.blocked_head = None
            self.waiters.remove(ticket)
            self.wake()

    async def fits(self, work, active):
        peers = [other for other in active if other.runtime is not None]
        if work.runtime is not None and peers and (
            not work.runtime or any(other.runtime != work.runtime for other in peers)
        ):
            return False
        # Continuous batching uses one inference thread pool, not one per slot.
        jobs = [work, *active]
        threads = sum(job.threads for job in jobs if not job.runtime)
        threads += max((job.threads for job in jobs if job.runtime), default=0)
        if threads > (os.cpu_count() or 1):
            return False
        available, slots = await self.capacity(work, bool(peers))
        return (available >= GIB + sum(job.ram for job in jobs)
                and (work.runtime is None or len(peers) < slots))

    def release(self, ticket):
        work = self.active.pop(ticket)
        if work.standalone_media and self.media_changed:
            self.media_changed()
        self.wake()

    def standalone_media_active(self):
        return any(work.standalone_media for work in self.active.values())

    def check_chat_submission(self, needs_llm):
        if needs_llm and self.standalone_media_active():
            raise ModelSwitchConflict()

    def unscoped_cancel_is_ambiguous(self):
        return bool(self.waiters) or len(self.active) > 1

    def check_model_switch(self, target):
        if target and any(w.generating_model and w.generating_model != target for w in self.active.values()):
            raise ModelSwitchConflict()

    @asynccontextmanager
    async def hold(self, work=Work(), check=None, on_wait=None):
        ticket = await self.acquire(work, check, on_wait)
        try:
            yield
        finally:
            self.release(ticket)


async def _capacity(work, runtime_busy):
    from neveai.routers import llamacpp

    ram = llamacpp._get_system_ram_info()["free"]
    slots = 1
    if runtime_busy and work.runtime:
        model_id, profile = work.runtime
        info = llamacpp.model_manager._loaded.get(model_id)
        if info and (profile is None or profile == info.chat_profile) and info.chat_slots > 1:
            if info.n_gpu_layers == 0 or sys.platform == "darwin":
                slots = info.chat_slots
            else:
                memory = await llamacpp._get_vram_info_cached()
                # Weights and KV are already resident. Keep a safety margin for
                # scratch buffers, not a second copy of the model per sequence.
                devices = memory.get("gpus") or []
                if devices and all(d["free"] >= min(512*MIB, max(256*MIB, d["total"] // 32)) for d in devices):
                    slots = info.chat_slots
    return ram, slots


chat_hardware = Admission(_capacity, model_session_changed)


def host_work(gib):
    # Transcription, separation and encoding can use several cores of their own.
    return Work(None, gib * GIB, max(1, (os.cpu_count() or 1) // 2))


def leased_stream(response, admission, ticket):
    from starlette.responses import StreamingResponse
    from neveai.utils.media_standby import _finish_before_cancelling

    class LeasedStream(StreamingResponse):
        async def __call__(self, scope, receive, send):
            try:
                await super().__call__(scope, receive, send)
            finally:
                try:
                    if close := getattr(self.body_iterator, "aclose", None):
                        await _finish_before_cancelling(close())
                finally:
                    admission.release(ticket)

    stream = LeasedStream(response.body_iterator, status_code=response.status_code, background=response.background)
    stream.raw_headers = response.raw_headers
    return stream


def classify(model_id, local, features, files, messages, profile, *, preparing=False):
    llm = model_id if local and not preparing else None
    if any(features.get(key) for key in (
        "stable_diffusion", "model3d_generation", "video_generation", "music_generation"
    )):
        # These runtimes deliberately put the conversation model in standby.
        standalone = any(features.get(k) for k in ("stable_diffusion", "model3d_generation", "video_generation"))
        return Work("", 4 * GIB, generating_model=None if standalone else llm, standalone_media=standalone)
    tools = any(features.get(k) for k in ("web_search", "deep_search", "file_generation"))
    if files or features.get("artifact_edit") or (tools and not local):
        return Work("", 2 * GIB, generating_model=llm)
    if local:
        # Vision/attachments can reload the encoder, or initialize other local models.
        exclusive = any(isinstance(m.get("content"), list) and any(
            isinstance(p, dict) and p.get("type") != "text" for p in m["content"]
        ) for m in messages)
        cpu_only = profile and dict(profile).get("n_gpu_layers") == 0
        threads = max(1, (os.cpu_count() or 1) // 2) if cpu_only else 1
        # Additional text slots need prompt, stream and response buffers only.
        ram = 2 * GIB if exclusive else (GIB if tools else 128 * MIB)
        return Work("" if exclusive else (model_id, profile), ram, threads, llm)
    return Work(None, GIB // 4)
