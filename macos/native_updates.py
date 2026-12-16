"""Update discovery and explicit handoff to the installer of this macOS snapshot."""

import asyncio
import platform
import re
import subprocess
import sys
from pathlib import Path

LLAMA_RELEASES = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=30"
REPAIR_HINT = "Feche a Neve e abra macos/instalar.command para instalar ou reparar."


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
        self.macos = Path(app).resolve().parents[1]  # macos/.runtime/app
        self.lock = asyncio.Lock()
        self.installer = None

    def project_version(self):
        return (self.macos.parent / "version.txt").read_text(encoding="utf-8-sig").strip()

    async def llama_version(self, session, *, ssl):
        async with session.get(LLAMA_RELEASES, ssl=ssl) as response:
            response.raise_for_status()
            tag, _ = native_llama_plan(await response.json(), platform.machine())
            return tag

    def state(self, user_id):
        # No staged packages and no restart transaction on macOS.
        return {"status": "idle", "mode": "native-installer"}

    async def start(self, targets, user_id):
        if not targets or not set(targets) <= {"neve", "llama"}:
            raise ValueError("Selecione Neve ou llama.cpp.")
        async with self.lock:
            if self.installer is None or self.installer.poll() is not None:
                script = self.macos / "manage.py"
                if not script.is_file():
                    raise ValueError(REPAIR_HINT)
                try:
                    # Use the already installed Cocoa bridge. The new window survives
                    # the launcher closing and only takes the runtime lock on confirmation.
                    self.installer = subprocess.Popen(
                        [sys.executable, str(script), "install"],
                        cwd=self.macos, stdin=subprocess.DEVNULL, start_new_session=True,
                    )
                except OSError as exc:
                    raise ValueError(REPAIR_HINT) from exc
        return {**self.state(user_id), "installer_opened": True}

    async def cancel(self, job_id, target, user_id):
        raise ValueError("Nao ha download preparado no macOS. " + REPAIR_HINT)

    def restart(self, user_id):
        raise ValueError("Nao ha reinicio automatico no macOS. " + REPAIR_HINT)
