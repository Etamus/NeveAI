"""Scope local-model standby to the GPU work that actually needs its memory."""

import asyncio
import logging
from contextlib import asynccontextmanager

log = logging.getLogger(__name__)


async def _finish_before_cancelling(operation):
    task = asyncio.ensure_future(operation)
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(task)
            break
        except asyncio.CancelledError:
            if task.cancelled():
                raise
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError
    return result


@asynccontextmanager
async def media_model_standby(model_manager, release_media):
    snapshot = None
    entered = False

    async def enter():
        nonlocal snapshot, entered
        snapshot = await model_manager.standby()
        entered = True

    async def cleanup():
        try:
            await release_media()
        finally:
            if snapshot and not model_manager.get_loaded_model_id():
                await model_manager.resume(snapshot)

    # Deliver an already pending Stop before starting the protected unload.
    await asyncio.sleep(0)
    try:
        # Capture the snapshot even if Stop arrives while unload is in flight.
        await _finish_before_cancelling(enter())
        yield
    except BaseException:
        if entered:
            try:
                await _finish_before_cancelling(cleanup())
            except Exception:
                log.exception("Media cleanup failed while handling a cancellation or error")
        raise
    else:
        await _finish_before_cancelling(cleanup())
