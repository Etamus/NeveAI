"""Install-time only. Provision, verify or pack the optional Windows file editor runtime."""

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from contextlib import ExitStack, contextmanager
from pathlib import Path, PureWindowsPath


ROOT = Path(__file__).resolve().parents[1]
PROBE = Path(__file__).with_name("probe_project_agent.mjs")
DIST = "node-v22.23.5-win-x64"
NODE_URL = f"https://nodejs.org/dist/v22.23.5/{DIST}.zip"
NODE_SHA256 = "4a191082e9706866830379d577d2cc8a50c776fcd9436a8d061b063ed0d9a0e3"
RUNTIME = Path("node_modules/.neve-runtime")
BUNDLE_NAME = "project-agent-win-x64.zip"


def digest(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def identity(package):
    return {"schema": 1, "platform": "win32-x64",
            "lockSha256": digest(package / "package-lock.json"),
            "packageSha256": digest(package / "package.json")}


def environment(node, package, work):
    # Use a fresh npm config/profile. No global npm plugins, NODE_OPTIONS, NODE_PATH,
    # user-level package configuration, or Pi credentials in installer probes.
    keep = {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "HTTP_PROXY", "HTTPS_PROXY",
            "NO_PROXY", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    system = Path(os.environ["SystemRoot"]) / "System32"
    profile = work / "profile"
    profile.mkdir(exist_ok=True)
    env.update(PATH=os.pathsep.join(map(str, (node.parent, system, system / "WindowsPowerShell/v1.0"))),
               TEMP=str(work), TMP=str(work), HOME=str(profile), USERPROFILE=str(profile),
               APPDATA=str(profile), LOCALAPPDATA=str(profile),
               npm_config_cache=str(work / "npm-cache"), npm_config_userconfig=str(work / "npmrc"),
               npm_config_globalconfig=str(work / "global-npmrc"), npm_config_update_notifier="false",
               CI="1")
    return env


def run(node, args, package, work, *, stdin=None, timeout=90):
    subprocess.run([node, *args], input=stdin, check=True, timeout=timeout,
                   cwd=package, env=environment(node, package, work))


def usable_node(directory, package, work):
    node = directory / "node.exe"
    if not (node.is_file() and (directory / "node_modules/npm/bin/npm-cli.js").is_file()):
        return False
    try:
        run(node, ["-e", "const [v,m]=process.versions.node.split('.').map(Number);"
                   "process.exit(Number(process.arch!=='x64'||v!==22||m<19))"], package, work)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def unpack(archive, target, *, bundle=False):
    # All extraction destinations are fresh installer-owned staging directories.
    with zipfile.ZipFile(archive) as src:
        for entry in src.infolist():
            parts = entry.filename.rstrip("/").split("/")
            if (any(part in ("", ".", "..") or ":" in part or "\\" in part or
                    PureWindowsPath(part).is_reserved() or part.endswith((" ", ".")) for part in parts)
                    or (bundle and not (parts == ["node.zip"] or parts[0] == "node_modules"))):
                raise ValueError(f"Unexpected archive path: {entry.filename!r}")
        src.extractall(target)


def portable_node(stage, *, download):
    archive = stage / "node.zip"
    if download:
        print(f"Downloading pinned {DIST}", flush=True)
        with urllib.request.urlopen(NODE_URL, timeout=45) as response, archive.open("wb") as out:
            shutil.copyfileobj(response, out)
    if digest(archive) != NODE_SHA256:
        raise ValueError("Portable Node archive SHA-256 mismatch")
    unpack(archive, stage)
    return stage / DIST


def prepare(node_dir, package, work):
    node = node_dir / "node.exe"
    run(node, [node_dir / "node_modules/npm/bin/npm-cli.js", "ci", "--omit=dev", "--ignore-scripts",
               "--engine-strict", "--no-audit", "--no-fund", "--no-bin-links", "--fetch-retries=1"],
        package, work, timeout=600)


def probe(node_dir, package, work):
    run(node_dir / "node.exe", ["--no-global-search-paths", "--input-type=module"],
        package, work, stdin=PROBE.read_bytes())


def check_entrypoint(node_dir, package, work):
    # EOF exercises the real imports/protocol without starting a task or inference.
    node = node_dir / "node.exe"
    result = subprocess.run([node, "--no-global-search-paths", package / "run.mjs"], cwd=package,
                            env=environment(node, package, work), input=b"", stdout=subprocess.PIPE,
                            check=True, timeout=20)
    frame = json.loads(result.stdout)
    if frame.get("type") != "result" or frame.get("ok") is not False:
        raise ValueError("The installed agent did not reject a closed input stream")


def read_marker(package):
    return json.loads((package / RUNTIME / "ready.json").read_bytes())


def write_marker(package, stamp):
    path = package / RUNTIME / "ready.json"
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(stamp) + "\n", encoding="ascii")
    tmp.replace(path)


def pack(stage, package, output):
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as out:
            out.write(stage / "node.zip", "node.zip", compress_type=zipfile.ZIP_STORED)
            for path in (package / "node_modules").rglob("*"):
                if path.is_file():
                    out.write(path, path.relative_to(package))
        temp.replace(output)
        output.with_suffix(".zip.sha256").write_text(digest(output) + "\n", encoding="ascii")
    finally:
        temp.unlink(missing_ok=True)


def replace_dir(source, destination, backup):
    if destination.exists():
        destination.rename(backup)
    try:
        source.rename(destination)
    except BaseException:
        if backup.exists():
            backup.rename(destination)
        raise


@contextmanager
def staging(stages, install):
    with ExitStack() as stack:
        if install:
            # Repair/update share two fixed destinations; never interleave their swaps.
            import msvcrt
            lock = stack.enter_context((stages / "install.lock").open("a+b"))
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        yield Path(stack.enter_context(tempfile.TemporaryDirectory(dir=stages)))


def perform(args):
    if sys.platform != "win32" or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise ValueError("Unsupported platform: file editing requires Windows x64 isolation")
    root = args.root.resolve(strict=True)
    package = root / "backend/project_agent"
    live_node = root / "tools/nodejs"
    marker = package / RUNTIME / "ready.json"
    stages = root / "tools/project-agent-stage"
    stages.mkdir(exist_ok=True, parents=True)
    with staging(stages, args.command == "install") as stage:
        existing_node = usable_node(live_node, package, stage)
        if getattr(args, "keep_node", False) and not existing_node:
            raise ValueError("No compatible installed Node; --keep-node forbids replacement")
        if args.command != "pack":
            try:
                stamp = identity(package)
                if read_marker(package) != stamp:
                    raise ValueError("Installed runtime does not match the agent lock/manifest")
                if not existing_node:
                    raise ValueError("Missing or incompatible project-local Node")
                probe(live_node, package, stage)
                check_entrypoint(live_node, package, stage)
                if not args.bundle:
                    return
            except (ValueError, OSError, subprocess.SubprocessError):
                if args.command == "verify":
                    raise
            marker.unlink(missing_ok=True)
        stamp = identity(package)
        candidate = stage / "package"
        candidate.mkdir()
        for name in ("package.json", "package-lock.json"):
            shutil.copyfile(package / name, candidate / name)
        if identity(candidate) != stamp:
            raise ValueError("Package changed while staging")

        bundle = args.bundle or (root / "packages" / BUNDLE_NAME)
        checksum = bundle.with_suffix(".zip.sha256")
        if args.command == "install" and (args.bundle or bundle.exists() or checksum.exists()):
            if digest(bundle) != checksum.read_text("ascii").strip().lower():
                raise ValueError("Offline payload SHA-256 mismatch")
            unpack(bundle, candidate, bundle=True)
            if read_marker(candidate) != stamp:
                raise ValueError("Offline payload does not match the shipped package/lockfile")
            (candidate / "node.zip").rename(stage / "node.zip")
            node_dir = live_node if existing_node else portable_node(stage, download=False)
        else:
            if args.offline:
                raise ValueError("No matching local runtime or offline payload; no downloads attempted")
            node_dir = (live_node if existing_node and args.command == "install"
                        else portable_node(stage, download=True))
            prepare(node_dir, candidate, stage)
        probe(node_dir, candidate, stage)
        if args.command == "pack":
            write_marker(candidate, stamp)
            pack(stage, candidate, args.output)
            return

        # Nothing is discoverable as ready during replacement, even if interrupted.
        (candidate / RUNTIME / "ready.json").unlink(missing_ok=True)
        if node_dir != live_node:
            replace_dir(node_dir, live_node, stage / "old-node")
        replace_dir(candidate / "node_modules", package / "node_modules", stage / "old-modules")
        probe(live_node, package, stage)
        check_entrypoint(live_node, package, stage)
        if identity(package) != stamp:
            raise ValueError("Package changed during installation")
        write_marker(package, stamp)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    modes = parser.add_subparsers(dest="command", required=True)
    install = modes.add_parser("install")
    install.add_argument("--bundle", type=Path)
    install.add_argument("--offline", action="store_true")
    install.add_argument("--keep-node", action="store_true", help="Refuse to install or replace shared Node")
    modes.add_parser("verify")
    modes.add_parser("pack").add_argument("--output", type=Path, required=True)
    parser.set_defaults(bundle=None, offline=False)
    args = parser.parse_args()
    try:
        perform(args)
    except (ValueError, OSError, KeyError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        print(f"Optional file editor unavailable: {error}", file=sys.stderr)
        return 1
    print(f"File editor runtime {args.command}: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
