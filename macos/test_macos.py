import ast
import asyncio
import hashlib
import importlib.util
import io
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adapt
import manage
import native_updates
import package_launchers
from package_launchers import package


class MacIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.here = Path(self.temp.name) / "macos"
        self.here.mkdir()
        self.patcher = patch.multiple(
            manage,
            HERE=self.here,
            RUNTIME=self.here / ".runtime",
            APP=self.here / ".runtime/app",
            STATE=self.here / ".runtime/installation.json",
            LOGS=self.here / ".runtime/logs",
        )
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_outside_write_rejected(self):
        with self.assertRaises(ValueError):
            manage.checked_path(self.here.parent / "Windows/.env")
        with self.assertRaises(ValueError):
            manage.checked_path(self.here)

    def test_json_written_only_inside(self):
        target = self.here / ".runtime/installation.json"
        manage.write_json(target, {"arch": "arm64"})
        self.assertEqual(json.loads(target.read_text()), {"arch": "arm64"})
        self.assertFalse(target.with_suffix(".tmp").exists())

    def test_host_must_be_mac(self):
        with patch.object(manage.sys, "platform", "win32"):
            with self.assertRaisesRegex(RuntimeError, "Exclusivo"):
                manage.native_arch()

    def test_intel_without_tools_fails_before_changing_existing_installation(self):
        manage.write_json(manage.STATE, {"verified_http": True})
        with (
            patch.object(manage, "native_arch", return_value="x86_64"),
            patch.object(manage, "get_json", return_value=[{"tag_name": "b20"}]),
            patch.object(manage, "developer_tools_available", return_value=False),
            patch.object(manage, "snapshot") as snapshot,
        ):
            with self.assertRaisesRegex(RuntimeError, "Command Line Tools"):
                manage._install(images=False)
        snapshot.assert_not_called()
        self.assertTrue(json.loads(manage.STATE.read_text())["verified_http"])

    def test_installer_offers_metal_generators_on_apple_silicon(self):
        with patch.object(manage.platform, "machine", return_value="arm64"):
            self.assertEqual(manage.InstallerAPI().capabilities(),
                             {"images": True, "music": True, "select_images": True, "select_music": True})
            manage.write_json(manage.STATE, {"images": False, "music": False})
            self.assertEqual(manage.InstallerAPI().capabilities(),
                             {"images": True, "music": True, "select_images": False, "select_music": False})
        with patch.object(manage.platform, "machine", return_value="x86_64"):
            self.assertEqual(manage.InstallerAPI().capabilities(),
                             {"images": False, "music": False, "select_images": False, "select_music": False})

    def test_identity_route_precedes_frontend(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from starlette.responses import HTMLResponse

        backend = types.ModuleType("neveai.main")
        backend.app = FastAPI()
        backend.app.state.config = types.SimpleNamespace(ENABLE_VIDEO_GENERATION=True,
            ENABLE_STABLE_DIFFUSION=True, ENABLE_MUSIC_GENERATION=False)
        frontend = FastAPI()

        @frontend.get("/{path:path}")
        def index(path):
            return HTMLResponse("<html>frontend</html>")

        backend.app.mount("/", frontend)
        spec = importlib.util.spec_from_file_location(
            "test_runtime_app", Path(__file__).parent / "runtime_app.py"
        )
        module = importlib.util.module_from_spec(spec)
        with (
            patch.dict(sys.modules, {"neveai.main": backend}),
            patch.dict(os.environ, {"NEVE_MACOS_INSTANCE": "test-instance",
                                    "ENABLE_STABLE_DIFFUSION": "false", "ENABLE_MUSIC_GENERATION": "true"}),
        ):
            spec.loader.exec_module(module)
            with TestClient(module.app) as client:
                self.assertEqual(
                    client.get("/health/macos").json(), {"instance": "test-instance"}
                )
                self.assertIn("<html>", client.get("/").text)
            self.assertFalse(backend.app.state.config.ENABLE_VIDEO_GENERATION)
            self.assertFalse(backend.app.state.config.ENABLE_STABLE_DIFFUSION)
            self.assertTrue(backend.app.state.config.ENABLE_MUSIC_GENERATION)

    def test_windows_data_is_not_used(self):
        env = manage.environment()
        self.assertTrue(env["DATA_DIR"].startswith(str(self.here)))
        self.assertEqual(env["USE_CUDA_DOCKER"], "false")
        self.assertEqual(env["ENABLE_VIDEO_GENERATION"], "false")
        self.assertEqual(env["PYTORCH_ENABLE_MPS_FALLBACK"], "1")
        self.assertTrue(
            env["DATABASE_URL"].startswith(
                "sqlite:///" + str(self.here).replace("\\", "/")
            )
        )
        self.assertTrue(env["npm_config_cache"].startswith(str(self.here)))
        self.assertTrue(env["PIP_CACHE_DIR"].startswith(str(self.here)))

    def test_archive_traversal_rejected(self):
        archive = self.here / "bad.zip"
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("../../Windows/.env", "bad")
        with self.assertRaises(ValueError):
            manage.unpack(archive, self.here / "stage")

    def test_tar_external_link_rejected(self):
        archive = self.here / "bad.tar.gz"
        with tarfile.open(archive, "w:gz") as output:
            link = tarfile.TarInfo("lib/native.dylib")
            link.type = tarfile.SYMTYPE
            link.linkname = "../../../outside"
            output.addfile(link)
        with self.assertRaises(ValueError):
            manage.unpack(archive, self.here / "stage")

    def test_valid_archive_extracted(self):
        archive = self.here / "good.zip"
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("bin/llama-server", "native")
        manage.unpack(archive, self.here / "stage")
        self.assertEqual((self.here / "stage/bin/llama-server").read_text(), "native")

    def test_download_checksum_failure_does_not_replace_file(self):
        destination = self.here / "binary"
        destination.write_bytes(b"existing")
        with patch.object(
            manage.urllib.request, "urlopen", return_value=io.BytesIO(b"bad")
        ):
            with self.assertRaisesRegex(RuntimeError, "Checksum"):
                manage.download("https://example.com/binary", destination, "0" * 64)
        self.assertEqual(destination.read_bytes(), b"existing")
        self.assertFalse(destination.with_suffix(".part").exists())

    def test_snapshot_and_repair_preserve_data_and_only_copy_runtime_inputs(self):
        source = self.here.parent
        shipped = Path(__file__).resolve().parent
        for name in ("runtime_app.py", "native_updates.py", "prepare_media.py"):
            shutil.copy2(shipped / name, self.here / name)
        allowed = (*manage.SNAPSHOT_FILES, "src/lib/chat.ts", "static/pyodide/python_stdlib.zip",
                   "static/static/llama-cpp-symbol.svg", "backend/neveai/models/files.py",
                   "backend/neveai/utils/dspark.py", "backend/neveai/retrieval/ocr_runtime.py",
                   "backend/neveai/voice_assets/neve.voice.gguf", "backend/neveai/migrations/script.py.mako")
        excluded = (".env", ".git/config", ".npmrc", "models/private.gguf", "components/engram/private.gguf",
                    "launchers/apply-update.ps1", "backend/bin/tool.exe", "backend/data/neve.db",
                    "backend/neveai/venv/a.py", "backend/neveai/utils/private.dll", "backend/neveai/data/neve.db",
                    "backend/neveai/frontend/index.html", "src/.env.local", "src/node_modules/x/index.js",
                    "static/artifacts/old/frame.js", "static/setup.exe")
        for name in (*allowed, *excluded):
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"from source")
        kept = (".env", "models/local.gguf", "components/mmproj/local.gguf", "components/dspark/local.gguf",
                "components/engram/local.gguf", "mmproj/legacy.gguf", "backend/bin/stable-diffusion-cpp/sd-cli")
        for name in kept:
            path = manage.APP / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"installed")
        db = manage.RUNTIME / "data/neve.db"
        db.parent.mkdir()
        db.write_bytes(b"conversations")
        with patch.object(manage, "SOURCE", source), patch.object(manage, "adapt_snapshot"):
            manage.snapshot()
            (source / "src/lib/chat.ts").write_bytes(b"updated")
            (manage.APP / "src/obsolete.ts").touch()
            manage.snapshot()
        for name in allowed:
            self.assertEqual((manage.APP / name).read_bytes(), (source / name).read_bytes(), name)
        for name in set(excluded) - {".env", ".npmrc"}:
            self.assertFalse((manage.APP / name).exists(), name)
        for name in kept:
            self.assertEqual((manage.APP / name).read_bytes(), b"installed", name)
        self.assertEqual(db.read_bytes(), b"conversations")
        self.assertEqual((manage.APP / ".npmrc").read_text().strip(), "engine-strict=true")
        self.assertFalse((manage.APP / "src/obsolete.ts").exists())
        self.assertEqual((manage.APP / "backend/neve_macos_updates.py").read_bytes(),
                         (shipped / "native_updates.py").read_bytes())

        manage.write_json(manage.STATE, {"verified_http": True})
        (source / "src/lib/chat.ts").write_bytes(b"incompatible")
        with (patch.object(manage, "SOURCE", source), patch.object(manage, "native_arch", return_value="arm64"),
              patch.object(manage, "adapt_snapshot", side_effect=RuntimeError("contrato"))):
            with self.assertRaisesRegex(RuntimeError, "contrato"):
                manage._install(images=False)
        self.assertEqual((manage.APP / "src/lib/chat.ts").read_bytes(), b"updated")
        self.assertTrue(json.loads(manage.STATE.read_text())["verified_http"])
        self.assertFalse(list(manage.RUNTIME.glob("snapshot-*")))

    def test_core_native_dependencies_are_architecture_specific(self):
        runtime = self.here / ".runtime"
        (manage.APP / "backend").mkdir(parents=True)
        manifest = Path("backend/requirements-runtime.txt")
        shutil.copy2(manage.SOURCE / manifest, manage.APP / manifest)
        with patch.object(manage, "SOURCE", runtime / "not-used"):
            apple = manage.requirements("arm64").read_text()
            self.assertIn("torch==2.11.0", apple)
            self.assertIn("pypandoc-binary==1.17", apple)
            self.assertNotIn("pypandoc==", apple)
            for dep in ("rapidocr==", "rapidocr-onnxruntime==", "pypdfium2==", "gguf>=", "rank-bm25==",
                        "faster-whisper==", "sherpa-onnx==", "pyobjc-framework-WebKit"):
                self.assertIn(dep, apple)
            for dep in ("pywin32", "onnxruntime-gpu", "nvidia-", "/whl/cu"):
                self.assertNotIn(dep, apple)
            intel = manage.requirements("x86_64").read_text()
            self.assertIn("torch==2.2.2", intel)
            self.assertIn("transformers==4.46.3", intel)
            self.assertIn("huggingface-hub>=0.34,<1", intel)
            self.assertIn("opencv-python-headless==4.11.0.86", intel)

    def test_source_contracts_and_mac_adaptation(self):
        source = Path(__file__).resolve().parents[1] / "backend/neveai"
        target = self.here / ".runtime/app/backend/neveai"
        (target / "routers").mkdir(parents=True)
        names = [
            "main.py",
            "routers/llamacpp.py",
            "routers/image_fast_generation.py",
            "routers/image_quality_generation.py",
            "routers/music_generation.py",
            "routers/model3d_generation.py",
        ]
        hashes = {name: (source / name).read_bytes() for name in names}
        for name in names:
            (target / name).write_bytes(hashes[name])
        component = target.parents[1] / "src/lib/components/chat/UnifiedModels.svelte"
        component.parent.mkdir(parents=True)
        original_component = (
            source.parents[1] / "src/lib/components/chat/UnifiedModels.svelte"
        )
        original_component_bytes = original_component.read_bytes()
        component.write_bytes(original_component_bytes)
        project = source.parents[1]
        frontend = (
            "src/app.html",
            "src/routes/(app)/+layout.svelte",
            "src/lib/components/layout/Sidebar.svelte",
            "src/lib/components/chat/Navbar.svelte",
            "src/lib/components/chat/Artifacts.svelte",
            "src/lib/components/chat/Settings/Updates.svelte",
            "src/lib/components/chat/ModelSelector/Selector.svelte",
            "src/lib/components/common/Dropdown.svelte",
            "src/lib/components/chat/MessageInput.svelte",
            "src/lib/components/chat/MessageInput/InputMenu.svelte",
            "src/lib/components/chat/MessageInput/ReasoningDropdown.svelte",
            "src/lib/components/NotificationToast.svelte",
        )
        frontend_originals = {name: (project / name).read_bytes() for name in frontend}
        for filename, content in frontend_originals.items():
            output = target.parents[1] / filename
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(content)
        (target.parents[1] / "static").mkdir(parents=True)
        adapt.adapt_snapshot(target.parents[1])
        artifacts = target.parents[1] / "src/lib/components/chat/Artifacts.svelte"
        self.assertIn("artifactPanel.showPopover()", artifacts.read_text())
        self.assertNotIn("requestFullscreen", artifacts.read_text())
        self.assertIn('href="/neve-macos.css"', (target.parents[1] / "src/app.html").read_text())
        self.assertEqual(
            (target.parents[1] / "static/neve-macos.css").read_bytes(),
            (adapt.HERE / "interface.css").read_bytes(),
        )
        layout = (target.parents[1] / "src/routes/(app)/+layout.svelte").read_text()
        self.assertIn("data-macos-sidebar-slot", layout)
        self.assertNotIn("animateSidebarPane", layout)
        sidebar = (target.parents[1] / "src/lib/components/layout/Sidebar.svelte").read_text()
        self.assertIn('id="sidebar"\n\t\tinert={$showSidebar}', sidebar)
        selector = (target.parents[1] / "src/lib/components/chat/ModelSelector/Selector.svelte").read_text()
        self.assertIn("items-baseline", selector)
        self.assertIn("use:alignMacModelChevron", selector)
        self.assertIn("data-macos-model-chevron", selector)
        self.assertEqual(
            (target.parents[1] / "src/lib/utils/alignMacModelChevron.ts").read_bytes(),
            (adapt.HERE / "align-model-chevron.ts").read_bytes(),
        )
        for name, content in frontend_originals.items():
            self.assertEqual((project / name).read_bytes(), content, name)
        fast = ast.parse((target / "routers/image_fast_generation.py").read_text(encoding="utf-8"))
        text = ast.unparse(fast)
        self.assertNotIn("https://download.pytorch.org/whl/cu130", text)
        self.assertIn("torch.backends.mps.is_available()", text)
        self.assertIn("https://pypi.org/simple", text)
        self.assertIn("numba>=0.61,<1", text)
        self.assertIn("GGUF_MODEL_BYTES, GGUF_MODEL_SHA256", text)
        music = (target / "routers/music_generation.py").read_text(encoding="utf-8")
        self.assertIn('"ACESTEP_LM_BACKEND": "mlx"', music)
        self.assertIn('ACE_STEP_MODEL = "acestep-v15-turbo"', music)
        main = (target / "main.py").read_text(encoding="utf-8")
        self.assertNotIn("from neveai.utils.prepared_updates import", main)
        self.assertIn('get_github_latest_release_tag(session, "Etamus/NeveAI")', main)
        self.assertIn("_prepared_updates.llama_version(", main)
        self.assertNotIn("requer Windows", text)
        self.assertIn("os.uname().machine != 'arm64'", text)
        self.assertNotIn(">VRAM</span>", component.read_text(encoding="utf-8"))
        self.assertEqual(original_component.read_bytes(), original_component_bytes)
        for name in names:
            compile((target / name).read_bytes(), name, "exec")
            self.assertEqual((source / name).read_bytes(), hashes[name])

    def test_pixal3d_postprocess_uses_cpu_for_topology_and_atlas_packing(self):
        from prepare_media import prepare_mesh_postprocess

        for relative in ("nodes_mesh_postprocess.py", "mesh3d/uv_unwrap/pack.py"):
            path = self.here / "comfy_extras" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("device = comfy.model_management.get_torch_device()\n", encoding="utf-8")
        prepare_mesh_postprocess(self.here)
        prepare_mesh_postprocess(self.here)
        for path in (self.here / "comfy_extras").rglob("*.py"):
            self.assertEqual(path.read_text(encoding="utf-8"), 'device = torch.device("cpu")\n')

    def update_routes(self):
        import anyio
        from fastapi import Depends, FastAPI, HTTPException, Request
        from pydantic import BaseModel

        # Load the shipped route definitions, without starting uvicorn, migrations
        # or model workers. The route signatures and Depends come from main.py.
        path = self.here / "main.py"
        shutil.copy2(manage.SOURCE / "backend/neveai/main.py", path)
        adapt.adapt_updater(path)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        tree.body = [n for n in tree.body if (
            getattr(n, "name", "") in {"UpdateDownloadForm", "UpdateCancelForm", "update_download_state",
                                        "prepare_app_update", "restart_prepared_update", "cancel_prepared_update",
                                        "get_app_latest_release_version", "get_github_latest_release_tag", "normalize_project_version",
                                        "is_project_update_available", "get_version_sort_key"}
            or isinstance(n, ast.ImportFrom) and n.module == "neve_macos_updates"
            or isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "_prepared_updates"
        )]
        app = FastAPI()
        app.state.redis = None

        def admin():
            raise HTTPException(403)

        ns = dict(app=app, anyio=anyio, BaseModel=BaseModel, Depends=Depends, BASE_DIR=manage.APP,
                  get_admin_user=admin, Request=Request, HTTPException=HTTPException,
                  get_verified_user=admin, list_tasks=AsyncMock(return_value=[]),
                  get_local_project_version=lambda: "v1.0", get_installed_llamacpp_info=lambda: {"current_tag": "b1"},
                  aiohttp=MagicMock(), ENABLE_VERSION_UPDATE_CHECK=True, AIOHTTP_CLIENT_SESSION_SSL=True,
                  log=MagicMock(), re=re)
        with patch.dict(sys.modules, {"neve_macos_updates": native_updates}):
            exec(compile(tree, str(path), "exec"), ns)
        return app, ns

    def test_update_routes_prepare_and_restart_only_after_admin_confirmation(self):
        from fastapi.testclient import TestClient

        async def prepare(manager, job, target):
            job["versions"][target] = "v2.0" if target == "neve" else "b2"

        app, ns = self.update_routes()
        with (TestClient(app) as client,
              patch.object(native_updates.NativeUpdates, "prepare_component", prepare),
              patch.dict(os.environ, {"NEVE_MACOS_INSTANCE": "fixture"})):
            base = "/api/updater/"
            for method, action, form in (("GET", "state", None), ("POST", "download", {"targets": ["neve"]}),
                                         ("POST", "cancel", {"target": "llama", "id": "job"}), ("POST", "restart", None)):
                self.assertEqual(client.request(method, base + action, json=form).status_code, 403)
            app.dependency_overrides[ns["get_admin_user"]] = lambda: types.SimpleNamespace(id="admin")
            self.assertEqual(client.get(base + "state").json(), {"status": "idle"})
            self.assertEqual(client.post(base + "restart").status_code, 409)
            for targets in ([], ["other"]):
                self.assertEqual(client.post(base + "download", json={"targets": targets}).status_code, 409)
            pending = client.post(base + "download", json={"targets": ["neve", "llama"]}).json()
            self.assertEqual(pending["status"], "downloading")
            client.portal.call(asyncio.sleep, 0)
            ready = client.get(base + "state").json()
            self.assertEqual((ready["status"], ready["versions"]), ("ready", {"neve": "v2.0", "llama": "b2"}))
            self.assertEqual(client.post(base + "download", json={"targets": ["neve"]}).status_code, 409)
            self.assertEqual(client.post(base + "restart").json()["status"], "restarting")
            self.assertEqual(native_updates.read_update(manage.RUNTIME)["instance"], "fixture")

    def test_cancel_one_component_preserves_the_other(self):
        async def exercise():
            async def prepare(manager, job, target):
                if target == "neve":
                    await asyncio.Future()
                job["versions"][target] = "b2"

            with patch.object(native_updates.NativeUpdates, "prepare_component", prepare):
                updates = native_updates.NativeUpdates(manage.APP)
                job = await updates.start(["neve", "llama"], "admin")
                await asyncio.sleep(0)
                state = await updates.cancel(job["id"], "neve", "admin")
                self.assertEqual(state["targets"], ["llama"])
                self.assertEqual(state["status"], "ready")

        asyncio.run(exercise())

    @unittest.skipUnless(sys.platform == "darwin", "APFS backup command requires macOS")
    def test_failed_llama_update_restores_working_installation(self):
        old = {"verified_http": True, "llama": "b1"}
        manage.write_json(manage.STATE, old)
        binary = manage.APP / "llamacpp-server/bin/llama-server"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"installed")
        job = {"id": "fixture", "versions": {"llama": "b2"}, "llama_plan": ["b2", None]}
        native_updates.write_update(manage.RUNTIME, {**job, "status": "restarting"})

        def install_llama(*args):
            binary.write_bytes(b"replacement")
            return "b2"

        with (patch.object(manage, "install_llama", side_effect=install_llama),
              patch.object(manage, "_start", side_effect=RuntimeError("probe failed"))):
            manage.apply_update(job)
        self.assertEqual(binary.read_bytes(), b"installed")
        self.assertEqual(json.loads(manage.STATE.read_text()), old)
        self.assertIn("probe failed", native_updates.read_update(manage.RUNTIME)["error"])

    def test_version_api_advertises_only_applicable_updates(self):
        from fastapi.testclient import TestClient

        app, ns = self.update_routes()
        app.dependency_overrides[ns["get_verified_user"]] = lambda: types.SimpleNamespace(id="user")
        session = MagicMock()
        ns["aiohttp"].ClientSession.return_value.__aenter__.return_value = session
        response = MagicMock()
        session.get.return_value.__aenter__.return_value = response
        response.json = AsyncMock(side_effect=[{"tag_name": "v2.0"}, []])
        with TestClient(app) as client, patch.object(native_updates.platform, "machine", return_value="arm64"):
            data = client.get("/api/version/updates").json()
            self.assertEqual((data["latest_tag"], data["neve_update_available"]), ("v2.0", True))
            self.assertEqual((data["llama_cpp"]["latest_tag"], data["llama_cpp"]["update_available"]), ("b1", False))
            session.get.assert_any_call(native_updates.NEVE_RELEASE, ssl=True)
            session.get.assert_any_call(native_updates.LLAMA_RELEASES, ssl=True)
            ns["ENABLE_VERSION_UPDATE_CHECK"] = False
            offline = client.get("/api/version/updates").json()
            self.assertEqual((offline["latest_tag"], offline["update_available"]), ("v1.0", False))
            self.assertEqual(session.get.call_count, 2)

    def test_installer_and_version_check_select_the_same_native_asset(self):
        digest = "sha256:" + "a" * 64

        def release(tag, suffix, sha=digest, draft=False):
            return {"tag_name": tag, "draft": draft, "assets": [
                {"name": f"llama-{tag}-bin-{suffix}", "digest": sha, "browser_download_url": "https://example.com/bin"}
            ]}

        releases = [release("b8", "win-cuda-13.4-x64.zip"), release("b7", "macos-arm64.tar.gz", draft=True),
                    release("b6", "macos-arm64.tar.gz", sha=None), release("b5", "macos-x64.tar.gz"),
                    release("b4", "macos-arm64.tar.gz")]
        updates = native_updates.NativeUpdates(manage.APP)
        session = MagicMock()
        response = MagicMock()
        session.get.return_value.__aenter__.return_value = response
        response.json = AsyncMock(return_value=releases)
        for arch, expected in (("arm64", "b4"), ("x86_64", "b5")):
            with patch.object(native_updates.platform, "machine", return_value=arch):
                self.assertEqual(asyncio.run(updates.llama_version(session, ssl=True)), expected)
            session.get.assert_called_with(native_updates.LLAMA_RELEASES, ssl=True)
            with (patch.object(manage, "get_json", return_value=releases),
                  patch.object(manage, "download", side_effect=RuntimeError("stop before download")) as download):
                with self.assertRaisesRegex(RuntimeError, "stop before download"):
                    manage.install_llama(arch, lambda _: None)
                archive = native_updates.native_llama_release(releases, arch)[1]["name"]
                download.assert_called_once_with("https://example.com/bin", manage.RUNTIME / "downloads" / archive, digest[7:])
        with self.assertRaises(RuntimeError):
            native_updates.native_llama_release(releases[:3], "arm64")

    def test_intel_compiles_an_official_tag_when_no_binary_is_published(self):
        releases = [{"tag_name": "b21", "draft": True}, {"tag_name": "b20", "assets": []}]
        self.assertEqual(native_updates.native_llama_plan(releases, "x86_64"), ("b20", None))
        with self.assertRaises(RuntimeError):
            native_updates.native_llama_plan(releases, "arm64")
        built = self.here / "build"
        built.mkdir()
        (built / "llama-server").write_bytes(b"new binary")
        with (
            patch.object(manage, "get_json", return_value=releases),
            patch.object(manage, "developer_tools_available", return_value=True),
            patch.object(manage, "build_llama", return_value=built) as build,
            patch.object(manage, "download") as download,
            patch.object(manage, "run") as run,
        ):
            self.assertEqual(manage.install_llama("x86_64", print), "b20")
            build.assert_called_once_with("x86_64", "b20", print)
            download.assert_not_called()
            self.assertEqual(run.call_args.args[0][1], "--version")
        self.assertEqual((manage.APP / "llamacpp-server/bin/llama-server").read_bytes(), b"new binary")
        self.assertEqual((manage.APP / "llamacpp-server/version.txt").read_text().splitlines(),
                         ["b20", "cpu", "official-source"])

    def test_failed_native_probe_preserves_previous_llama_runtime(self):
        root = manage.APP / "llamacpp-server"
        (root / "bin").mkdir(parents=True)
        (root / "bin/llama-server").write_bytes(b"old binary")
        (root / "version.txt").write_text("b19\ncpu\n")
        built = self.here / "build"
        built.mkdir()
        (built / "llama-server").write_bytes(b"new binary")
        with (
            patch.object(manage, "get_json", return_value=[{"tag_name": "b20"}]),
            patch.object(manage, "developer_tools_available", return_value=True),
            patch.object(manage, "build_llama", return_value=built),
            patch.object(manage, "run", side_effect=RuntimeError("native probe failed")),
        ):
            with self.assertRaisesRegex(RuntimeError, "native probe failed"):
                manage.install_llama("x86_64", print)
        self.assertEqual((root / "bin/llama-server").read_bytes(), b"old binary")
        self.assertEqual((root / "version.txt").read_text(), "b19\ncpu\n")

    def test_uv_python_and_scripts_parse(self):
        root = Path(__file__).resolve().parent
        for path in root.glob("*.py"):
            ast.parse(path.read_text(encoding="utf-8"))
        text = (root / "bootstrap.sh").read_text()
        self.assertIn('UV_PYTHON_INSTALL_DIR="$HERE/.runtime/python"', text)
        self.assertNotIn("sudo ", text)
        self.assertIn("shasum -a 256", text)

    def test_shell_entrypoints_parse(self):
        root = Path(__file__).resolve().parent
        bash = self.find_bash()
        for path in (*root.glob("*.sh"), *root.glob("*.command")):
            with self.subTest(script=path.name):
                subprocess.run([bash, "-n", str(path)], check=True, capture_output=True)

    def test_packaged_launchers_have_executable_bits(self):
        target = package(self.here / "launchers.zip")
        with zipfile.ZipFile(target) as archive:
            names = archive.namelist()
            self.assertIsNone(archive.testzip())
            self.assertEqual(set("macos/" + n for n in package_launchers.FILES) - set(names), set())
            self.assertEqual(archive.read("macos/native_updates.py"), Path(native_updates.__file__).read_bytes())
            self.assertFalse(any("/.runtime/" in name for name in names))
            for app in package_launchers.APPS:
                contents = f"macos/{app}/Contents/"
                info = archive.read(contents + "Info.plist")
                seal = archive.read(contents + "_CodeSignature/CodeResources")
                self.assertNotIn(b"\r\n", info)
                self.assertNotIn(b"\r\n", seal)
                executable = plistlib.loads(info)["CFBundleExecutable"]
                self.assertIn(contents + "MacOS/" + executable, names)
                for resource, digests in plistlib.loads(seal).get("files2", {}).items():
                    self.assertEqual(hashlib.sha256(archive.read(contents + resource)).digest(), digests["hash2"])
            for name in names:
                if name.endswith((".command", ".sh", "/NeveLaunch", "/applet", "/NeveHost")):
                    self.assertEqual(
                        archive.getinfo(name).external_attr >> 16 & 0o777, 0o755
                    )

    def test_desktop_host_declares_microphone_and_loopback(self):
        root = Path(__file__).resolve().parent / "native/Neve.app"
        info = plistlib.loads((root / "Contents/Info.plist").read_bytes())
        self.assertTrue(info["NSMicrophoneUsageDescription"])
        domains = info["NSAppTransportSecurity"]["NSExceptionDomains"]
        self.assertEqual(set(domains), {"127.0.0.1"})
        self.assertTrue(domains["127.0.0.1"]["NSExceptionAllowsInsecureHTTPLoads"])

    def test_archive_normalizes_windows_line_endings(self):
        (self.here / "instalar.command").write_bytes(b"#!/bin/bash\r\necho ready\r\n")
        with patch.multiple(package_launchers, __file__=str(self.here / "package_launchers.py"),
                            FILES=("instalar.command",), APPS=()):
            target = package(self.here / "normalized.zip")
        with zipfile.ZipFile(target) as archive:
            self.assertNotIn(b"\r\n", archive.read("macos/instalar.command"))

    def test_archive_preserves_native_launcher_bytes(self):
        binary = self.here / "Iniciar Neve.app/Contents/MacOS/applet"
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"\xcf\xfa\xed\xfe\r\n\x00\x01")
        with patch.multiple(package_launchers, __file__=str(self.here / "package_launchers.py"),
                            FILES=(binary.relative_to(self.here).as_posix(),), APPS=()):
            target = package(self.here / "native.zip")
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(
                archive.read("macos/Iniciar Neve.app/Contents/MacOS/applet"),
                binary.read_bytes(),
            )

    def find_bash(self):
        bash = shutil.which("bash") or shutil.which("bash.exe")
        if os.name == "nt":
            candidate = Path("C:/Program Files/Git/bin/bash.exe")
            bash = str(candidate) if candidate.exists() else None
        if not bash:
            self.skipTest("Bash unavailable")
        return bash

    def test_launcher_logs_bootstrap_failure_and_preserves_exit_code(self):
        bash = self.find_bash()
        root = Path(__file__).resolve().parent
        (self.here / "launch.sh").write_bytes((root / "launch.sh").read_bytes())
        (self.here / "instalar.command").touch()
        (self.here / "bootstrap.sh").write_text(
            '#!/bin/bash\nprintf "fixture startup failure\\n" >&2\nexit 37\n',
            newline="\n",
        )
        mockbin = self.here / "mockbin"
        mockbin.mkdir()
        uname = mockbin / "uname"
        uname.write_text('#!/bin/sh\nprintf "Darwin\\n"\n', newline="\n")
        uname.chmod(0o755)
        env = os.environ.copy()
        # Git Bash expects POSIX paths in PATH; convert Windows fixture paths explicitly.
        directory = str(mockbin)
        if os.name == "nt":
            directory = "/" + directory[0].lower() + directory[2:].replace("\\", "/")
        env["PATH"] = directory + ":" + "/usr/bin:/bin"
        env["NEVE_TEST_BIN"] = directory
        env["NEVE_MACOS_NO_ALERT"] = "1"
        result = subprocess.run(
            [
                bash,
                "-c",
                'export PATH="$NEVE_TEST_BIN:/usr/bin:/bin"; exec /bin/bash "$1" install',
                "--",
                str(self.here / "launch.sh"),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 37, result.stderr)
        self.assertIn("fixture startup failure", result.stdout)
        self.assertIn("nao iniciou", result.stderr)
        log = self.here / ".runtime/logs/bootstrap-install.log"
        self.assertIn("fixture startup failure", log.read_text())
        if sys.platform == "darwin":
            self.assertTrue(os.access(self.here / "instalar.command", os.X_OK))


if __name__ == "__main__":
    unittest.main()
