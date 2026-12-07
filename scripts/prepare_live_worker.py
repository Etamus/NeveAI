"""Read-only CLI. Recovery is an explicit operation on an in-memory checkpoint."""
import hashlib
import json
from pathlib import Path
import subprocess
import time
from urllib import request

import psutil


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PYTHON = BACKEND / "neveai/venv/Scripts/python.exe"
PROFILE = ("filename", "engram_mode", "n_gpu_layers", "n_ctx", "mmproj_filename",
           "cache_type", "speculative_decoding", "token_prediction", "prioritize_gpu")
BASE = "http://127.0.0.1:8080"
LOCAL = request.build_opener(request.ProxyHandler({}))


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def api(path, *, base=BASE, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = request.Request(base + path, data=data, headers={"Content-Type": "application/json"})
    with LOCAL.open(req, timeout=5 if data is None else 300) as response:
        return json.load(response)


def listeners(port):
    return {c.pid for c in psutil.net_connections(kind="tcp")
            if c.status == psutil.CONN_LISTEN and c.laddr.port == port}


def model_rows():
    return api("/llamacpp/models/loaded")["models"]


def idle(backend, model):
    require(listeners(8080) == {backend.pid} and backend.is_running(), "Backend identity changed")
    require(api("/health")["status"] is True and api("/api/tasks")["tasks"] == [], "Backend busy or unhealthy")
    children = backend.children(recursive=True)
    engines = [c for c in children if c.ppid() == backend.pid and c.name().lower() == "llama-server.exe"]
    require(len(engines) == 1, "Expected one native engine")
    native = engines[0]
    require(all(c == native or (c.ppid() == native.pid and c.name().lower() == "conhost.exe")
                for c in children), "Unexpected child processes")
    ports = {c.laddr.port for c in native.net_connections(kind="tcp") if c.status == psutil.CONN_LISTEN}
    require(len(ports) == 1, "Cannot identify the native listener")
    port = ports.pop()
    require(listeners(port) == {native.pid}, "Ambiguous native listener")
    base = f"http://127.0.0.1:{port}"
    require(api("/health", base=base)["status"] == "ok", "Engine unhealthy")
    slots = api("/slots", base=base)
    require(slots and all(s["is_processing"] is False for s in slots), "Engine busy")
    rows = model_rows()
    require(len(rows) == 1 and all(rows[0][k] == model[k] for k in
            (*PROFILE, "id", "is_loaded", "context_auto", "engram_effective_mode", "engram_filename", "speculative_method")),
            "Resident profile changed")
    return native, port, len(slots)


def worker_ready():
    pkg = BACKEND / "project_agent"
    expected = {"schema": 1, "platform": "win32-x64"}
    for key, filename in (("lockSha256", "package-lock.json"), ("packageSha256", "package.json")):
        expected[key] = hashlib.sha256((pkg / filename).read_bytes()).hexdigest()
    require((ROOT / "tools/nodejs/node.exe").is_file() and
            json.loads((pkg / "node_modules/.neve-runtime/ready.json").read_bytes()) == expected,
            "Worker runtime is missing or stale")


class Checkpoint:
    def __init__(self):
        owners = listeners(8080)
        require(len(owners) == 1, "Ambiguous backend listener")
        self.old = psutil.Process(owners.pop())
        launcher = self.old.parent()
        require(launcher and Path(launcher.exe()) == PYTHON, "Unexpected backend launcher")
        self.argv = launcher.cmdline()
        require(self.argv[1:] == ["-m", "uvicorn", "neveai.main:app", "--host", "0.0.0.0", "--port", "8080"]
                and Path(self.old.cwd()) == BACKEND and self.old.cmdline()[1:] == self.argv[1:],
                "Unexpected backend invocation")
        self.env = self.old.environ()  # Memory only; never serialize or print.
        rows = model_rows()
        require(len(rows) == 1 and rows[0]["is_loaded"] and "qwen" in rows[0]["id"].lower(), "Expected one resident Qwen")
        self.model = rows[0]
        status = api("/llamacpp/status")
        require(Path(status["server_binary_path"]).is_file(), "Missing native engine")
        require((Path(status["models_dir"]) / self.model["filename"]).is_file(), "Missing model")
        if self.model["has_engram"]:
            require((Path(status["engram_dir"]) / self.model["engram_filename"]).is_file(), "Missing Engram")
        worker_ready()
        self.native, self.port, self.slots = idle(self.old, self.model)
        self.spawned = None

    def recheck(self):
        worker_ready()
        require(idle(self.old, self.model) == (self.native, self.port, self.slots), "Engine identity changed")

    def restore_after_stop(self):
        """Call in the same interpreter AFTER an authorized, separately guarded stop.

        Never terminates anything. Retries recognize only our own new backend.
        """
        require(not self.old.is_running() and not self.native.is_running(), "Original processes still present")
        if self.spawned is None:
            require(not listeners(8080) and not listeners(self.port), "A listener replaced the original")
            with (ROOT / "logs/backend-activation.log").open("ab") as log:
                self.spawned = subprocess.Popen([str(PYTHON), *self.argv[1:]], cwd=BACKEND, env=self.env,
                                                stdout=log, stderr=subprocess.STDOUT,
                                                creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(90):
            require(self.spawned.poll() is None, "Replacement exited")
            owners = listeners(8080)
            if owners:
                require(all(psutil.Process(pid).ppid() == self.spawned.pid or pid == self.spawned.pid for pid in owners),
                        "Another process claimed 8080")
                try:
                    if api("/health")["status"] is True:
                        break
                except OSError:
                    pass
            time.sleep(1)
        else:
            raise RuntimeError("Replacement did not become ready")
        backend = psutil.Process(next(iter(owners)))
        require(api("/api/tasks")["tasks"] == [], "Tasks arrived during recovery")
        if not model_rows():
            require(not listeners(self.port) and not backend.children(recursive=True), "Native engine already starting")
            payload = {k: self.model[k] for k in PROFILE}
            if self.model["context_auto"]:
                payload["n_ctx"] = 0
            api("/llamacpp/models/load", body=payload)
        require(idle(backend, self.model)[2] == self.slots, "Slot count changed after recovery")


if __name__ == "__main__":
    snapshot = Checkpoint()
    time.sleep(2)
    snapshot.recheck()
    print(json.dumps({"backend_pid": snapshot.old.pid, "native_pid": snapshot.native.pid,
                      "native_port": snapshot.port, "idle_slots": snapshot.slots,
                      "worker_runtime": "verified", "profile": {k: snapshot.model[k] for k in PROFILE},
                      "action": "read-only preflight"}))
