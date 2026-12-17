"""Prepare native update packages while the macOS application is running."""

import asyncio
import hashlib
import json
import os
import platform
import re
import shutil
import uuid
from pathlib import Path

LLAMA_RELEASES = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=30"
NEVE_RELEASE = "https://api.github.com/repos/Etamus/NeveAI/releases/latest"
NEVE_TAG = re.compile(r"v?\d+(?:\.\d+)+")
DOWNLOAD_HOSTS = {
    "api.github.com", "github.com", "codeload.github.com",
    "release-assets.githubusercontent.com", "objects.githubusercontent.com",
}


def update_state_path(runtime):
    return runtime / "updates/state.json"


def read_update(runtime):
    try:
        return json.loads(update_state_path(runtime).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"status": "idle"}


def write_update(runtime, job):
    path = update_state_path(runtime)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(job), encoding="utf-8")
    temporary.replace(path)


def newer(current, candidate):
    def numbers(tag):
        parts = list(map(int, re.findall(r"\d+", tag)))
        while parts and parts[-1] == 0:
            parts.pop()
        return parts

    return numbers(candidate) > numbers(current)


def native_llama_release(releases, arch):
    suffix = {"arm64": "arm64", "x86_64": "x64"}[arch]
    for release in releases:
        tag = release.get("tag_name", "")
        if release.get("draft") or not re.fullmatch(r"b\d+", tag):
            continue
        for asset in release.get("assets", []):
            if (
                asset.get("name") == f"llama-{tag}-bin-macos-{suffix}.tar.gz"
                and re.fullmatch(r"sha256:[0-9a-f]{64}", asset.get("digest") or "")
                and asset.get("browser_download_url", "").startswith("https://")
            ):
                return tag, asset
    raise RuntimeError(f"Nenhum binario verificado do llama.cpp para macOS {arch}.")


def native_llama_plan(releases, arch):
    try:
        return native_llama_release(releases, arch)
    except RuntimeError:
        if arch != "x86_64":
            raise
    # Upstream currently publishes Apple Silicon binaries, but Intel can build
    # the official tagged source with Apple's Command Line Tools.
    for release in releases:
        tag = release.get("tag_name", "")
        if not release.get("draft") and not release.get("prerelease") and re.fullmatch(r"b\d+", tag):
            return tag, None
    raise RuntimeError("Nenhuma release oficial do llama.cpp para compilar no Mac Intel.")


class NativeUpdates:
    def __init__(self, app):
        self.app = Path(app).resolve()
        self.runtime = self.app.parent
        self.lock = asyncio.Lock()
        self.worker = None
        self.transfers = {}
        self.job = None

    async def llama_version(self, session, *, ssl):
        async with session.get(LLAMA_RELEASES, ssl=ssl) as response:
            response.raise_for_status()
            tag, _ = native_llama_plan(await response.json(), platform.machine())
            return tag

    def state(self, user_id):
        job = read_update(self.runtime)
        if job.get("owner") not in (None, user_id):
            return {"status": "idle"}
        if job["status"] == "downloading" and (self.worker is None or self.worker.done()):
            return {**job, "status": "failed", "error": "Download interrompido. Tente novamente."}
        return {key: value for key, value in job.items() if key not in {"owner", "instance", "llama_plan"}}

    async def start(self, targets, user_id):
        if not targets or not set(targets) <= {"neve", "llama"}:
            raise ValueError("Selecione Neve ou llama.cpp.")
        async with self.lock:
            previous = read_update(self.runtime)
            if previous["status"] in {"ready", "restarting", "applying"} or (
                self.worker and not self.worker.done()
            ):
                raise ValueError("Ja existe uma atualizacao em andamento.")
            if previous.get("id"):
                shutil.rmtree(self.runtime / "updates" / previous["id"], ignore_errors=True)
            job = {
                "id": uuid.uuid4().hex, "owner": user_id, "status": "downloading",
                "targets": list(dict.fromkeys(targets)), "versions": {}, "components": {},
            }
            write_update(self.runtime, job)
            self.job = job
            self.transfers = {target: asyncio.create_task(self.prepare_component(job, target))
                              for target in job["targets"]}
            self.worker = asyncio.create_task(self.finish(job))
            return self.state(user_id)

    async def cancel(self, job_id, target, user_id):
        async with self.lock:
            job = read_update(self.runtime)
            if (
                job.get("id") != job_id or job.get("owner") != user_id
                or job["status"] != "downloading" or target not in job["targets"]
                or not self.worker or self.worker.done()
            ):
                raise ValueError("Nenhum download ativo para cancelar.")
            self.remove_target(self.job, target)
            write_update(self.runtime, self.job)
            task = self.transfers[target]
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if all(transfer.done() for transfer in self.transfers.values()):
                await self.worker
            return self.state(user_id)

    def restart(self, user_id):
        job = read_update(self.runtime)
        if job["status"] != "ready" or job.get("owner") != user_id:
            raise ValueError("Nenhuma atualizacao pronta para aplicar.")
        instance = os.environ.get("NEVE_MACOS_INSTANCE")
        if not instance:
            raise ValueError("Abra a Neve pelo inicializador do macOS para aplicar a atualizacao.")
        write_update(self.runtime, {**job, "status": "restarting", "instance": instance})
        return self.state(user_id)

    async def prepare_component(self, job, target):
        import httpx

        folder = self.runtime / "updates" / job["id"]
        try:
            folder.mkdir(exist_ok=True)
            async with httpx.AsyncClient(timeout=60) as client:
                if target == "neve":
                    tag = await self.project_version(client)
                    current = (self.app / "version.txt").read_text(encoding="utf-8-sig").strip()
                    if not NEVE_TAG.fullmatch(tag) or not newer(current, tag):
                        raise ValueError("Nenhuma versao mais recente da Neve disponivel.")
                    job["versions"]["neve"] = tag
                    url = f"https://codeload.github.com/Etamus/NeveAI/zip/refs/tags/{tag}"
                    await self.download(client, url, folder / "neve.zip", job, "neve")
                else:
                    response = await client.get(LLAMA_RELEASES)
                    response.raise_for_status()
                    tag, asset = native_llama_plan(response.json(), platform.machine())
                    version = self.app / "llamacpp-server/version.txt"
                    current = version.read_text(encoding="utf-8-sig").partition("\n")[0] if version.is_file() else ""
                    if not newer(current, tag):
                        raise ValueError("Nenhuma versao mais recente do llama.cpp disponivel.")
                    job["versions"]["llama"] = tag
                    job["llama_plan"] = [tag, {key: asset[key] for key in (
                        "name", "digest", "browser_download_url"
                    )} if asset else None]
                    if asset:
                        await self.download(client, asset["browser_download_url"], folder / asset["name"],
                                            job, "llama", asset["digest"].removeprefix("sha256:"))
        except Exception as exc:
            self.remove_target(job, target)
            job["error"] = str(exc)
            write_update(self.runtime, job)

    @staticmethod
    def remove_target(job, target):
        job["targets"].remove(target)
        job["versions"].pop(target, None)
        job["components"].pop(target, None)
        if target == "llama":
            job.pop("llama_plan", None)

    @staticmethod
    async def project_version(client):
        import httpx

        try:
            response = await client.get(NEVE_RELEASE)
            response.raise_for_status()
            return response.json().get("tag_name", "").strip()
        except (httpx.HTTPError, ValueError):
            response = await client.get("https://github.com/Etamus/NeveAI/releases/latest")
            location = response.headers.get("location", "")
            match = re.search(r"/Etamus/NeveAI/releases/tag/([^/?#]+)$", location)
            if not response.is_redirect or not match:
                raise ValueError("Nao foi possivel consultar a ultima release da Neve.")
            return match[1]

    async def finish(self, job):
        await asyncio.gather(*self.transfers.values(), return_exceptions=True)
        if job["targets"]:
            status = "ready"
        else:
            status = "failed" if job.get("error") else "cancelled"
            shutil.rmtree(self.runtime / "updates" / job["id"], ignore_errors=True)
        write_update(self.runtime, {**job, "status": status})

    async def download(self, client, url, destination, job, target, checksum=None):
        import httpx

        for _ in range(8):
            address = httpx.URL(url)
            if address.scheme != "https" or address.host not in DOWNLOAD_HOSTS:
                raise ValueError("Endereco de download da atualizacao invalido.")
            async with client.stream("GET", address) as response:
                if response.is_redirect:
                    url = response.url.join(response.headers["location"])
                    continue
                response.raise_for_status()
                size = int(response.headers.get("content-length", 0))
                digest = hashlib.sha256()
                received = 0
                last = 0
                with destination.open("wb") as output:
                    async for chunk in response.aiter_bytes(1024 * 1024):
                        received += len(chunk)
                        if received > 8 * 1024**3:
                            raise ValueError("Pacote de atualizacao excede 8 GiB.")
                        output.write(chunk)
                        digest.update(chunk)
                        now = asyncio.get_running_loop().time()
                        if now - last >= 0.2:
                            job["components"][target] = {
                                "progress": int(100 * received / size) if size else 0,
                                "indeterminate": not size, "bytes": received,
                            }
                            write_update(self.runtime, job)
                            last = now
                if (size and size != received) or (checksum and digest.hexdigest() != checksum):
                    raise ValueError("Pacote de atualizacao incompleto ou com checksum invalido.")
                job["components"][target] = {"progress": 100}
                write_update(self.runtime, job)
                return
        raise ValueError("Redirecionamentos excessivos no download.")
