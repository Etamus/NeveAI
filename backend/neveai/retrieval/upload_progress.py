"""Short-lived milestones for uploads in the local backend; never retain document contents."""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock

_lock = Lock()
_active = {}
_watchers = {}
_upload = ContextVar("preparing_upload", default=None)


def _notify(file_id, progress):
    for loop, queue in _watchers.get(file_id, ()):
        loop.call_soon_threadsafe(queue.put_nowait, progress)


def extraction_progress(percent):
    file_id = _upload.get()
    if file_id is not None:
        milestone(file_id, percent)


@contextmanager
def track(file_id):
    with _lock:
        _active[file_id] = 2
        _notify(file_id, 2)
    token = _upload.set(file_id)
    try:
        yield
    finally:
        _upload.reset(token)
        with _lock:
            _active.pop(file_id, None)
            _notify(file_id, None)


def milestone(file_id, percent):
    with _lock:
        if file_id in _active and percent > _active[file_id]:
            _active[file_id] = percent
            _notify(file_id, percent)


@contextmanager
def _watch(file_id):
    entry = asyncio.get_running_loop(), asyncio.Queue()
    with _lock:
        _watchers.setdefault(file_id, set()).add(entry)
        if file_id in _active:
            entry[1].put_nowait(_active[file_id])
    try:
        yield entry[1]
    finally:
        with _lock:
            _watchers[file_id].remove(entry)
            if not _watchers[file_id]:
                del _watchers[file_id]


async def events(file_id, read_state, timeout):
    # Subscribe before reading the database so a fast worker cannot finish in the gap.
    with _watch(file_id) as queue:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        last = -1
        while loop.time() < deadline:
            row = await read_state()
            if row is None:
                yield {"status": "not_found"}
                return
            status = row.get("status")
            if not status:
                return
            if status != "pending":
                yield {"status": status, **({"error": row.get("error")} if status == "failed" else {})}
                return
            if last == -1:
                yield {"status": status}
                last = 0
            while True:
                try:
                    value = await asyncio.wait_for(queue.get(), timeout=1)
                except asyncio.TimeoutError:
                    break  # Also observe terminal state from another process or deletion.
                if value is None:
                    break
                if value > last:
                    last = value
                    yield {"status": status, "progress": value}

