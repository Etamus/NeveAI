"""Replay the packaged file editor runtime in a clean, offline Windows install."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import project_agent_runtime as runtime


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def must_fail(action, message):
    try:
        action()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Expected failure ({message}): {str(error).splitlines()[0]}")
    else:
        raise AssertionError(message)


def replay(root, archive, previous=None):
    source = runtime.ROOT / "backend/project_agent"
    package = root / "backend/project_agent"
    shutil.copytree(source, package, ignore=shutil.ignore_patterns("node_modules", ".neve-runtime"))
    asset = Path("backend/neveai/export_assets/three-r182.min.js")
    (root / asset).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(runtime.ROOT / asset, root / asset)
    marker = package / runtime.RUNTIME / "ready.json"
    node = root / "tools/nodejs/node.exe"
    lock = package / "package-lock.json"

    def invoke(command="install", bundle=None, keep_node=False):
        runtime.perform(SimpleNamespace(command=command, root=root, bundle=bundle, offline=True, keep_node=keep_node))

    with patch.object(sys, "platform", "darwin"):
        must_fail(invoke, "macOS must remain unsupported")
        check(not (root / "tools").exists(), "Unsupported install made changes")
    must_fail(invoke, "No offline payload or system fallback")
    check(not node.exists() and not marker.exists(), "Missing payload published readiness")
    bad = root / "bad.zip"
    bad.write_bytes(b"truncated release")
    bad.with_suffix(".zip.sha256").write_text("0" * 64)
    must_fail(lambda: invoke(bundle=bad), "Bad archive checksum")
    check(not node.exists() and not marker.exists(), "Broken archive was published")

    assets = root / "packages"
    assets.mkdir()
    shipped = assets / runtime.BUNDLE_NAME
    shutil.copyfile(archive, shipped)
    shutil.copyfile(archive.with_suffix(".zip.sha256"), shipped.with_suffix(".zip.sha256"))
    must_fail(lambda: invoke(keep_node=True), "A runtime-only migration cannot provision shared Node")
    invoke()
    shipped.unlink()
    shipped.with_suffix(".zip.sha256").unlink()
    check(json.loads(marker.read_bytes()) == runtime.identity(package), "Unexpected marker")
    node_time = node.stat().st_mtime_ns
    ready_time = marker.stat().st_mtime_ns
    invoke("verify")
    invoke()
    check(marker.stat().st_mtime_ns == ready_time and node.stat().st_mtime_ns == node_time,
          "Offline repair needlessly reinstalled")
    check({p.name for p in (root / "tools/project-agent-stage").iterdir()} == {"install.lock"},
          "Left cache/staging data behind")
    with tempfile.TemporaryDirectory(dir=root) as work:
        runtime.run(node, ["--no-global-search-paths", Path(__file__).with_name("test_artifact_edit_worker.mjs").resolve(), package],
                    package, Path(work), timeout=120)
        runtime.run(node, ["--no-global-search-paths", "--test", "test/browser-check.test.mjs"],
                    package, Path(work), timeout=120)

    mods = package / "node_modules"
    if previous:
        check(runtime.digest(previous) == previous.with_suffix(".zip.sha256").read_text("ascii").strip().lower(),
              "Previous release checksum mismatch")
        old = root / "previous"
        runtime.unpack(previous, old, bundle=True)
        check(runtime.read_marker(old) != runtime.identity(package), "Migration requires an older marker")
        mods.rename(root / "held-back-modules")
        (old / "node_modules").rename(mods)
        must_fail(lambda: invoke("verify"), "Stale installed modules cannot satisfy the new lock")
        must_fail(lambda: invoke(bundle=previous, keep_node=True), "Stale offline payload must be rejected")
        invoke(bundle=archive, keep_node=True)
        check(runtime.read_marker(package) == runtime.identity(package), "Migration did not publish new marker")

    for name in ("@earendil-works/pi-agent-core", "@earendil-works/pi-ai", "playwright",
                 "quickjs-emscripten", "@jitl", "isomorphic-git", "memfs", ".neve-runtime/browsers"):
        check(not (mods / name).exists(), f"Obsolete runtime payload: {name}")
    (mods / "parse5").rename(root / "held-back-parser")
    must_fail(lambda: invoke("verify"), "Missing private parser must fail verification")
    invoke(bundle=archive, keep_node=True)
    check(node.stat().st_mtime_ns == node_time, "Runtime-only repair replaced shared Node")
    invoke("verify")

    with lock.open("ab") as f:
        f.write(b"\n")
    must_fail(lambda: invoke(bundle=archive), "A changed lock cannot reuse an old payload")
    check(not marker.exists(), "Failed update left a stale ready marker")
    check(node.is_file(), "Failed optional update removed shared portable Node")
    check((package / "package.json").read_bytes() == (source / "package.json").read_bytes(),
          "Setup rewrote the source manifest")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--previous-bundle", type=Path, help="Verify offline migration from this release")
    args = parser.parse_args()
    archive = args.bundle.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="neve ship ") as directory:
        root = Path(directory)
        poison = str(root / "absent-global")
        isolation = dict(PATH=poison, NODE_PATH=poison, NODE_OPTIONS="--invalid-global-option",
                         npm_config_cache=poison,
                         HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1", NO_PROXY="")
        # In addition to unusable proxies/caches, make either provisioner an immediate test failure.
        with (patch.dict(os.environ, isolation),
              patch.object(runtime.urllib.request, "urlopen", side_effect=AssertionError("Unexpected download")),
              patch.object(runtime, "prepare", side_effect=AssertionError("Unexpected npm install"))):
            replay(root, archive, args.previous_bundle)
    print("Offline file editor ship test: OK")


if __name__ == "__main__":
    main()
