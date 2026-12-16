"""Isolated installer/launcher. No writes outside macos/ and no shared Windows data."""

import argparse
import contextlib
import gzip
import hashlib
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
import zipfile
import uuid
from pathlib import Path

from adapt import adapt_snapshot
from native_updates import LLAMA_RELEASES, native_llama_plan

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent
RUNTIME = HERE / ".runtime"
APP = RUNTIME / "app"
PYTHON = RUNTIME / "venv/bin/python"
NODE_VERSION = "v22.23.3"
STATE = RUNTIME / "installation.json"
LOGS = RUNTIME / "logs"
MEDIA_TAG = "b6.1.1"
MEDIA_SHA256 = {
    "ffmpeg-darwin-arm64.gz": "8923876afa8db5585022d7860ec7e589af192f441c56793971276d450ed3bbfa",
    "ffmpeg-darwin-x64.gz": "929b375c1182d956c51f7ac25e0b2b0411fb01f6f407aa15c9758efeb4242106",
    "ffprobe-darwin-arm64.gz": "d986a8ec7b030899fe66a8a288ed809a3543338705a3ce178cfb85869c5d80be",
    "ffprobe-darwin-x64.gz": "d4da574d6e2e197bd259b47d69cf262df9e312af24ad960444f6d806d3d4c186",
}


def checked_path(path):
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(HERE.resolve()) or resolved == HERE.resolve():
        raise ValueError(f"Escrita fora do ambiente macOS recusada: {path}")
    return resolved


@contextlib.contextmanager
def runtime_lock():
    import fcntl

    checked_path(RUNTIME)
    checked_path(APP)
    RUNTIME.mkdir(parents=True, exist_ok=True)
    for name in ("tmp", "data", "logs", "cache"):
        checked_path(RUNTIME / name).mkdir(parents=True, exist_ok=True)
    with (RUNTIME / "runtime.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(
                "O ambiente macOS ja esta em uso. Feche a Neve antes de instalar/reparar."
            )
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def write_json(path, value):
    path = checked_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    temporary.replace(path)


def download(url, destination, sha256=None):
    if not url.startswith("https://"):
        raise ValueError("Download sem HTTPS recusado")
    destination = checked_path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if sha256 and destination.is_file():
        with destination.open("rb") as cached:
            if hashlib.file_digest(cached, "sha256").hexdigest() == sha256:
                return
    temporary = destination.with_suffix(destination.suffix + ".part")
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Neve-macOS"})
        with (
            urllib.request.urlopen(request, timeout=180) as response,
            temporary.open("wb") as output,
        ):
            shutil.copyfileobj(response, output)
        if sha256:
            with temporary.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != sha256:
                    raise RuntimeError(f"Checksum incorreto: {destination.name}")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def get_json(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Neve-macOS"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def unpack(archive, destination):
    destination = checked_path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as package:
            for info in package.infolist():
                target = (destination / info.filename).resolve()
                if (
                    not target.is_relative_to(destination)
                    or (info.external_attr >> 16) & 0o170000 == 0o120000
                ):
                    raise ValueError("Caminho inseguro no ZIP")
            package.extractall(destination)
    else:
        with tarfile.open(archive) as package:
            for member in package.getmembers():
                if (
                    not (destination / member.name)
                    .resolve()
                    .is_relative_to(destination)
                ):
                    raise ValueError("Caminho inseguro no TAR")
                if member.issym() or member.islnk():
                    base = destination / member.name if member.issym() else destination
                    target = (
                        (base.parent / member.linkname).resolve()
                        if member.issym()
                        else (base / member.linkname).resolve()
                    )
                    if not target.is_relative_to(destination):
                        raise ValueError("Link externo no TAR")
                elif not (member.isfile() or member.isdir()):
                    raise ValueError("Tipo inseguro no TAR")
            package.extractall(destination, filter="data")


def native_arch():
    if sys.platform != "darwin":
        raise RuntimeError(
            "Exclusivo do macOS; nenhuma instalacao Windows sera modificada."
        )
    arch = platform.machine()
    if arch not in ("arm64", "x86_64"):
        raise RuntimeError(f"Arquitetura nao suportada: {arch}")
    translated = subprocess.run(
        ["/usr/sbin/sysctl", "-in", "sysctl.proc_translated"],
        capture_output=True,
        text=True,
    )
    if translated.stdout.strip() == "1":
        raise RuntimeError("Execute sem Rosetta, com Python ARM64 nativo.")
    if int(platform.mac_ver()[0].split(".")[0]) < 14:
        raise RuntimeError("macOS 14 ou posterior necessario.")
    return arch


def environment():
    env = os.environ.copy()
    env.update(
        {
            "PYTHONPATH": str(APP / "backend"),
            "PYTHONNOUSERSITE": "1",
            "DATA_DIR": str(RUNTIME / "data"),
            "CACHE_DIR": str(RUNTIME / "data/cache"),
            "WHISPER_MODEL_DIR": str(RUNTIME / "data/cache/whisper/models"),
            "DATABASE_URL": "sqlite:///" + (RUNTIME / "data/neve.db").as_posix(),
            "PIP_CACHE_DIR": str(RUNTIME / "cache/pip"),
            "npm_config_cache": str(RUNTIME / "cache/npm"),
            "TMPDIR": str(RUNTIME / "tmp"),
            "FRONTEND_BUILD_DIR": str(APP / "build"),
            "STATIC_DIR": str(APP / "backend/neveai/static"),
            "HF_HOME": str(RUNTIME / "cache/huggingface"),
            "XDG_CACHE_HOME": str(RUNTIME / "cache"),
            "UV_CACHE_DIR": str(RUNTIME / "cache/uv"),
            "UV_PYTHON_INSTALL_DIR": str(RUNTIME / "python"),
            "NLTK_DATA": str(RUNTIME / "cache/nltk"),
            "TORCH_HOME": str(RUNTIME / "cache/torch"),
            "PYTORCH_ENABLE_MPS_FALLBACK": "1",
            "USE_CUDA_DOCKER": "false",
            "OFFICECLI_SKIP_UPDATE": "1",
            "OFFICECLI_NO_AUTO_RESIDENT": "1",
            "ENV": "production",
            "ENABLE_VIDEO_GENERATION": "false",
            "CORS_ALLOW_ORIGIN": "http://127.0.0.1:8080;http://localhost:8080",
        }
    )
    node = (
        RUNTIME
        / f'tools/node-{NODE_VERSION}-darwin-{ "arm64" if platform.machine() == "arm64" else "x64" }/bin'
    )
    env["PATH"] = os.pathsep.join(
        [
            str(node),
            str(PYTHON.parent),
            str(RUNTIME / "tools/uv"),
            str(RUNTIME / "tools/media"),
            env.get("PATH", ""),
        ]
    )
    return env


def run(args, cwd=APP, emit=print, env=None):
    emit("$ " + " ".join(map(str, args)))
    with subprocess.Popen(
        list(map(str, args)),
        cwd=cwd,
        env=env or environment(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    ) as proc:
        for line in proc.stdout:
            emit(line.rstrip())
        code = proc.wait()
    if code:
        raise RuntimeError(f"Comando falhou (codigo {code}); consulte o log: {args[0]}")


SNAPSHOT_TREES = ("src", "static", "backend/neveai")
SNAPSHOT_FILES = (
    "package.json", "package-lock.json", "svelte.config.js", "vite.config.ts",
    "tailwind.config.js", "postcss.config.js", "tsconfig.json", "LICENSE.txt",
    "version.txt", "backend/requirements-runtime.txt", "backend/prepare_video_edit.py",
)
RUNTIME_DIRS = ("models", "components/mmproj", "components/dspark", "components/engram",
                "logs", "llamacpp-server/bin")
BACKEND_PACKAGES = {"internal", "migrations", "models", "retrieval", "routers", "socket",
                    "storage", "tools", "utils", "voice_assets"}
BACKEND_ASSETS = {"alembic.ini", "migrations/README", "migrations/script.py.mako",
                  "utils/STUDIO-REMASTER-LICENSE.txt", "voice_assets/neve.voice.gguf"}
WEB_SUFFIXES = {".svelte", ".ts", ".js", ".mjs", ".css", ".json", ".html", ".map",
                ".svg", ".png", ".webp", ".ico", ".ttf", ".woff", ".woff2", ".mp3",
                ".txt", ".md", ".wasm"}


def snapshot_ignore(directory, names):
    directory = Path(directory)
    backend = SOURCE / "backend/neveai"
    ignored = []
    for name in names:
        path = directory / name
        if (name.startswith(".") or name in {"__pycache__", "venv", "node_modules", "data", "cache"}
                or path.is_symlink() or path == SOURCE / "static/artifacts"):
            ignored.append(name)
        elif path.is_relative_to(backend):
            relative = path.relative_to(backend)
            if path.is_dir():
                allowed = relative.parts[0] in BACKEND_PACKAGES
            else:
                allowed = path.suffix == ".py" or relative.as_posix() in BACKEND_ASSETS
            if not allowed:
                ignored.append(name)
        elif not path.is_dir() and path.suffix not in WEB_SUFFIXES:
            # Pyodide's browser wheels/stdlib archives are assets, not native dependencies.
            if path.parent != SOURCE / "static/pyodide" or path.suffix not in {".whl", ".zip"}:
                ignored.append(name)
    return ignored


def snapshot():
    overlays = {"backend/neve_macos_app.py": "runtime_app.py",
                "backend/neve_macos_updates.py": "native_updates.py"}
    outputs = (*SNAPSHOT_TREES, *SNAPSHOT_FILES, *overlays, ".npmrc")
    for name in (*outputs, *RUNTIME_DIRS):
        path = APP / name
        if checked_path(path) != HERE.resolve() / path.relative_to(HERE):
            raise ValueError(f"Link inesperado no destino do snapshot: {path}")
    checked_path(RUNTIME).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=RUNTIME, prefix="snapshot-") as folder:
        stage = Path(folder)
        for name in (*SNAPSHOT_TREES, *SNAPSHOT_FILES):
            source = SOURCE / name
            if source.resolve() != SOURCE.resolve() / name:
                raise ValueError(f"Link inesperado na origem do snapshot: {name}")
            if name in SNAPSHOT_TREES:
                shutil.copytree(source, stage / name, ignore=snapshot_ignore)
            else:
                shutil.copy2(source, stage / name)
        for name, source in overlays.items():
            shutil.copy2(HERE / source, stage / name)
        (stage / ".npmrc").write_text("engine-strict=true\n", encoding="utf-8")
        adapt_snapshot(stage)
        for name in outputs:
            target = APP / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if name in SNAPSHOT_TREES and target.exists():
                shutil.rmtree(target)
            (stage / name).replace(target)
    for name in RUNTIME_DIRS:
        (APP / name).mkdir(parents=True, exist_ok=True)


def install_node(arch):
    name = f'node-{NODE_VERSION}-darwin-{ "arm64" if arch == "arm64" else "x64" }'
    binary = RUNTIME / f"tools/{name}/bin/node"
    if binary.exists():
        return binary.parent
    checksums = (
        urllib.request.urlopen(
            f"https://nodejs.org/dist/{NODE_VERSION}/SHASUMS256.txt", timeout=60
        )
        .read()
        .decode()
    )
    archive_name = name + ".tar.gz"
    checksum = next(
        line.split()[0]
        for line in checksums.splitlines()
        if line.split()[-1] == archive_name
    )
    archive = RUNTIME / f"downloads/{archive_name}"
    download(
        f"https://nodejs.org/dist/{NODE_VERSION}/{archive_name}", archive, checksum
    )
    unpack(archive, RUNTIME / "tools")
    binary.chmod(0o755)
    (binary.parent / "npm").resolve().chmod(0o755)
    return binary.parent


def install_media(arch, emit):
    architecture = "arm64" if arch == "arm64" else "x64"
    target = checked_path(RUNTIME / "tools/media")
    target.mkdir(parents=True, exist_ok=True)
    for command in ("ffmpeg", "ffprobe"):
        name = f"{command}-darwin-{architecture}.gz"
        archive = RUNTIME / "downloads" / name
        download(
            f"https://github.com/eugeneware/ffmpeg-static/releases/download/{MEDIA_TAG}/{name}",
            archive,
            MEDIA_SHA256[name],
        )
        with tempfile.TemporaryDirectory(dir=target, prefix="media-") as folder:
            candidate = Path(folder) / command
            with gzip.open(archive, "rb") as source, candidate.open("wb") as output:
                shutil.copyfileobj(source, output)
            candidate.chmod(0o755)
            run([candidate, "-version"], emit=emit)
            candidate.replace(target / command)
    return MEDIA_TAG


def install_llama(arch, emit, plan=None):
    tag, asset = plan or native_llama_plan(get_json(LLAMA_RELEASES), arch)
    emit(f"llama.cpp {tag}: {arch}")
    root = APP / "llamacpp-server"
    root.mkdir(parents=True, exist_ok=True)
    version = root / "version.txt"
    destination = root / "bin"
    if version.is_file() and version.read_text(encoding="utf-8").splitlines()[:1] == [tag]:
        try:
            run([destination / "llama-server", "--version"], emit=emit)
        except (OSError, RuntimeError):
            pass
        else:
            return tag
    with tempfile.TemporaryDirectory(dir=root, prefix="llama-stage-") as folder:
        stage = Path(folder)
        binaries = None
        origin = "official-source"
        if asset:
            archive = RUNTIME / "downloads" / asset["name"]
            download(asset["browser_download_url"], archive, asset["digest"].removeprefix("sha256:"))
            unpack(archive, stage / "archive")
            server = next((stage / "archive").rglob("llama-server"), None)
            if not server:
                raise RuntimeError("llama-server ausente no arquivo oficial.")
            server.chmod(0o755)
            try:
                run([server, "--version"], emit=emit)
                binaries = server.parent
                origin = asset["name"]
            except (OSError, RuntimeError):
                emit("Binario oficial incompativel; tentando compilar a mesma release.")
        if binaries is None:
            if not developer_tools_available():
                raise RuntimeError(
                    "Este Mac precisa compilar llama.cpp. Instale os Command Line Tools "
                    "(xcode-select --install) e execute o instalador novamente."
                )
            binaries = build_llama(arch, tag, emit)

        candidate = stage / "bin"
        candidate.mkdir()
        for item in binaries.iterdir():
            if item.is_file():
                output = candidate / item.name
                shutil.copy2(item, output)
                output.chmod(0o755)
        run([candidate / "llama-server", "--version"], emit=emit)
        backend = "metal" if arch == "arm64" else "cpu"
        next_version = stage / "version.txt"
        next_version.write_text(f"{tag}\n{backend}\n{origin}\n", encoding="utf-8")
        backup = root / ("bin-backup-" + uuid.uuid4().hex)
        if destination.exists():
            destination.replace(backup)
        try:
            candidate.replace(destination)
            next_version.replace(version)
        except OSError:
            if destination.exists():
                destination.replace(candidate)
            if backup.exists():
                backup.replace(destination)
            raise
        if backup.exists():
            shutil.rmtree(checked_path(backup))
    return tag


def build_llama(arch, tag, emit):
    run(["/usr/bin/xcrun", "--find", "clang"], emit=emit)
    run([PYTHON, "-m", "pip", "install", "cmake>=3.25,<5"], emit=emit)
    repo = checked_path(RUNTIME / "sources/llama.cpp")
    origin = "https://github.com/ggml-org/llama.cpp"
    if not repo.exists():
        repo.parent.mkdir(parents=True, exist_ok=True)
        run(["/usr/bin/git", "init", repo], emit=emit)
    run(["/usr/bin/git", "-C", repo, "fetch", "--depth=1", origin, f"refs/tags/{tag}"], emit=emit)
    run(["/usr/bin/git", "-C", repo, "checkout", "--detach", "FETCH_HEAD"], emit=emit)
    build = repo / f"build-{tag}-{arch}"
    cmake = PYTHON.parent / "cmake"
    run(
        [cmake, "-S", repo, "-B", build, "-DCMAKE_BUILD_TYPE=Release", "-DBUILD_SHARED_LIBS=OFF",
         f'-DGGML_METAL={"ON" if arch == "arm64" else "OFF"}', "-DGGML_OPENMP=OFF",
         f"-DCMAKE_OSX_ARCHITECTURES={arch}", "-DCMAKE_OSX_DEPLOYMENT_TARGET=14.0"],
        emit=emit,
    )
    run(
        [cmake, "--build", build, "--parallel", str(min(os.cpu_count() or 2, 8)),
         "--target", "llama-server", "llama-cli", "llama-fit-params"],
        emit=emit,
    )
    return build / "bin"


def install_images(arch, emit):
    # Compile locally: upstream macOS archives can require a newer OS than the user's Mac.
    run(["/usr/bin/xcrun", "--find", "clang"], emit=emit)
    run([PYTHON, "-m", "pip", "install", "cmake>=3.25,<5"], emit=emit)
    repo = RUNTIME / "sources/stable-diffusion.cpp"
    if not repo.exists():
        repo.parent.mkdir(parents=True, exist_ok=True)
        run(
            [
                "/usr/bin/git",
                "clone",
                "--recursive",
                "https://github.com/leejet/stable-diffusion.cpp",
                repo,
            ],
            emit=emit,
        )
    revision = subprocess.check_output(
        ["/usr/bin/git", "-C", str(repo), "rev-parse", "HEAD"], text=True
    ).strip()
    cmake = PYTHON.parent / "cmake"
    build = repo / "build-neve"
    run(
        [
            cmake,
            "-S",
            repo,
            "-B",
            build,
            "-DCMAKE_BUILD_TYPE=Release",
            "-DBUILD_SHARED_LIBS=OFF",
            f'-DSD_METAL={ "ON" if arch == "arm64" else "OFF" }',
            "-DGGML_OPENMP=OFF",
            "-DGGML_METAL_EMBED_LIBRARY=ON",
            "-DCMAKE_OSX_DEPLOYMENT_TARGET=14.0",
        ],
        emit=emit,
    )
    run(
        [
            cmake,
            "--build",
            build,
            "--config",
            "Release",
            "--parallel",
            str(min(os.cpu_count() or 2, 8)),
        ],
        emit=emit,
    )
    binary = next(build.rglob("sd-cli"), None)
    if not binary:
        raise RuntimeError("Build de imagem terminou sem sd-cli.")
    target = APP / "backend/bin/stable-diffusion-cpp"
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy2(binary, target / "sd-cli")
    for item in binary.parent.iterdir():
        if item.is_file() and item.suffix in (".metal", ".metallib", ".dylib"):
            shutil.copy2(item, target / item.name)
    (target / "sd-cli").chmod(0o755)
    run([target / "sd-cli", "--help"], emit=emit)
    return revision


def requirements(arch):
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    by_name = {}
    manifest = APP / "backend/requirements-runtime.txt"
    for line in manifest.read_text(encoding="utf-8-sig").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            by_name[canonicalize_name(Requirement(line).name)] = line
    by_name.update(
        {
            "torch": "torch==2.11.0" if arch == "arm64" else "torch==2.2.2",
            "torchvision": (
                "torchvision==0.26.0" if arch == "arm64" else "torchvision==0.17.2"
            ),
            "pywebview": "pywebview>=5,<7",
            "pyobjc-framework-cocoa": "pyobjc-framework-Cocoa",
            "pyobjc-framework-webkit": "pyobjc-framework-WebKit",
        }
    )
    if arch != "arm64":
        by_name["numpy"] = "numpy>=1.26,<2"
        by_name["opencv-python-headless"] = "opencv-python-headless==4.11.0.86"
        by_name["huggingface-hub"] = "huggingface-hub>=0.34,<1"
        by_name["transformers"] = "transformers==4.46.3"
        by_name["sentence-transformers"] = "sentence-transformers==2.7.0"
        by_name["onnxruntime"] = "onnxruntime==1.19.2"
    by_name.pop("pypandoc", None)
    by_name["pypandoc-binary"] = "pypandoc-binary==1.17"
    path = RUNTIME / "requirements-macos.txt"
    path.write_text("\n".join(by_name.values()) + "\n", encoding="utf-8")
    return path


def install(images=True, music=True, emit=print, *, studio_assets=True):
    with runtime_lock():
        _install(images, music, emit, studio_assets=studio_assets)


def developer_tools_available():
    result = subprocess.run(
        ["/usr/bin/xcode-select", "-p"], capture_output=True, text=True
    )
    if result.returncode != 0:
        return False
    clang = subprocess.run(["/usr/bin/xcrun", "--find", "clang"], capture_output=True, text=True)
    return clang.returncode == 0 and Path(clang.stdout.strip()).is_file()


def _install(images=True, music=True, emit=print, *, studio_assets=True):
    arch = native_arch()
    if images and arch != "arm64":
        emit("Os modelos Neve Image oferecidos pela interface precisam de Apple Silicon. Continuando sem imagens.")
        images = False
    if images and not developer_tools_available():
        raise RuntimeError(
            "Para preparar imagens, instale os Command Line Tools da Apple "
            "(xcode-select --install), ou desmarque imagens / use --no-images."
        )
    llama_plan = None
    if arch == "x86_64":
        llama_plan = native_llama_plan(get_json(LLAMA_RELEASES), arch)
        if llama_plan[1] is None and not developer_tools_available():
            raise RuntimeError(
                "Nao ha binario oficial recente para este Mac Intel. Instale os "
                "Command Line Tools (xcode-select --install) antes de iniciar a instalacao."
            )
    LOGS.mkdir(parents=True, exist_ok=True)
    snapshot()
    STATE.unlink(missing_ok=True)
    emit("Instalando dependencias Python nativas...")
    run([PYTHON, "-m", "ensurepip", "--upgrade"], emit=emit)
    run(
        [PYTHON, "-m", "pip", "install", "--upgrade", "pip", "wheel", "setuptools"],
        emit=emit,
    )
    run([PYTHON, "-m", "pip", "install", "-r", requirements(arch)], emit=emit)
    run([PYTHON, "-m", "pip", "check"], emit=emit)
    node = install_node(arch)
    media = install_media(arch, emit)
    run([node / "npm", "ci", "--no-audit", "--no-fund"], emit=emit)
    run([node / "npm", "run", "build"], emit=emit)
    run([node / "node", APP / "node_modules/@officecli/officecli/officecli.js", "--version"], emit=emit)
    llama = install_llama(arch, emit, llama_plan)
    sd_revision = install_images(arch, emit) if images else None
    config = APP / ".env"
    if not config.exists():
        config.write_text(
            "NEVE_SECRET_KEY="
            + os.urandom(32).hex()
            + "\n",
            encoding="utf-8",
        )
        config.chmod(0o600)
    env = environment()
    env["ENABLE_STABLE_DIFFUSION"] = str(images).lower()
    env["ENABLE_MUSIC_GENERATION"] = str(music).lower()
    maker_setup = APP / "backend/prepare_video_edit.py"
    studio_ready = False
    if studio_assets and maker_setup.is_file():
        emit("Preparando os modelos locais do Neve Studio...")
        try:
            run([PYTHON, maker_setup], emit=emit, env=env)
            studio_ready = True
        except RuntimeError:
            emit("Modelos locais do Neve Studio nao preparados. Execute Reparar para concluir.")
    # Import validation discovers missing/transitive dependencies before declaring installation complete.
    run(
        [
            PYTHON,
            "-c",
            'import neve_macos_app, torch, torchvision, pypdfium2, rapidocr, rapidocr_onnxruntime; '
            'import onnxruntime as ort; assert "CPUExecutionProvider" in ort.get_available_providers(); '
            'print("MPS:", torch.backends.mps.is_available())',
        ],
        emit=emit,
        env=env,
    )
    run(
        [
            PYTHON,
            "-c",
            'import nltk, os; [nltk.download(name, download_dir=os.environ["NLTK_DATA"], raise_on_error=True) for name in ("punkt_tab", "averaged_perceptron_tagger_eng")]',
        ],
        emit=emit,
        env=env,
    )
    write_json(
        STATE,
        {
            "arch": arch,
            "llama": llama,
            "node": NODE_VERSION,
            "media": media,
            "images": images,
            "music": music,
            "studio_assets": studio_ready,
            "sd_revision": sd_revision,
            "installed_at": time.time(),
            "verified_http": False,
        },
    )
    emit("Verificando inicializacao real do backend e frontend...")
    try:
        _start(smoke=True)
    except Exception:
        STATE.unlink(missing_ok=True)
        raise
    state = json.loads(STATE.read_text())
    state["verified_http"] = True
    write_json(STATE, state)
    frozen = subprocess.check_output([str(PYTHON), "-m", "pip", "freeze"], text=True)
    (RUNTIME / "requirements-installed.lock").write_text(frozen, encoding="utf-8")
    emit("Instalacao concluida. Abra iniciar.command.")


def healthy(url, instance=None):
    try:
        with urllib.request.urlopen(
            url + ("/health/macos" if instance else "/health"), timeout=1
        ) as response:
            return response.status == 200 and (
                instance is None or json.load(response).get("instance") == instance
            )
    except (OSError, ValueError):
        return False


def terminate_owned(process):
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)


def start(browser=False, smoke=False):
    with runtime_lock():
        _start(browser, smoke)


def probe_native_dependencies():
    state = json.loads(STATE.read_text(encoding="utf-8"))
    env = environment()
    run([APP / "llamacpp-server/bin/llama-server", "--version"], env=env)
    for command in ("ffmpeg", "ffprobe"):
        run([RUNTIME / "tools/media" / command, "-version"], env=env)
    run([PYTHON, "-m", "pip", "check"], env=env)
    run(
        [PYTHON, "-c",
         'import AppKit, WebKit, webview, av, cv2, ctranslate2, sherpa_onnx, pypandoc; '
         'import numpy as np, onnxruntime as ort, torch; '
         'from neveai.retrieval.ocr_runtime import get_ocr_engine; '
         'assert "CPUExecutionProvider" in ort.get_available_providers(); '
         'assert ctranslate2.get_supported_compute_types("cpu"); '
         'print("Pandoc:", pypandoc.get_pandoc_version()); '
         'get_ocr_engine()(np.full((96, 160, 3), 255, dtype=np.uint8)); '
         'print("Cocoa/OCR CPU OK; MPS:", torch.backends.mps.is_available())'],
        env=env,
    )
    if state.get("studio_assets"):
        run([PYTHON, APP / "backend/prepare_video_edit.py", "--check"], env=env)


def _start(browser=False, smoke=False):
    native_arch()
    if not STATE.is_file() or not (APP / "build/index.html").is_file():
        raise RuntimeError("Instalacao incompleta. Execute instalar.command.")
    state = json.loads(STATE.read_text())
    if not smoke and not state.get("verified_http"):
        raise RuntimeError(
            "Verificacao HTTP pendente; execute instalar.command para reparar."
        )
    if state["arch"] != platform.machine():
        raise RuntimeError(
            "Reinstale neste Mac; o ambiente pertence a outra arquitetura."
        )
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", 8080))
        except OSError:
            raise RuntimeError(
                "Porta 8080 ocupada. Nenhum processo externo foi encerrado."
            )
    env = environment()
    env["ENABLE_STABLE_DIFFUSION"] = str(state["images"] and state["arch"] == "arm64").lower()
    env["ENABLE_MUSIC_GENERATION"] = str(state["music"]).lower()
    instance = uuid.uuid4().hex
    env["NEVE_MACOS_INSTANCE"] = instance
    LOGS.mkdir(parents=True, exist_ok=True)
    url = "http://127.0.0.1:8080"
    with (LOGS / "backend.log").open("a", encoding="utf-8") as log:
        proc = subprocess.Popen(
            [
                str(PYTHON),
                "-m",
                "uvicorn",
                "neve_macos_app:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8080",
            ],
            cwd=APP / "backend",
            env=env,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
        try:
            deadline = time.monotonic() + 600
            while not healthy(url, instance):
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(
                        "Backend nao iniciou; veja macos/.runtime/logs/backend.log."
                    )
                time.sleep(0.25)
            if smoke:
                with urllib.request.urlopen(url + "/", timeout=10) as response:
                    if (
                        response.status != 200
                        or b"<html" not in response.read().lower()
                    ):
                        raise RuntimeError("Frontend nao foi servido corretamente.")
                with urllib.request.urlopen(
                    url + "/api/config", timeout=10
                ) as response:
                    config = json.load(response)
                if config.get("status") is not True or not config.get("version") or not isinstance(config.get("features"), dict):
                    raise RuntimeError("A configuracao HTTP do backend nao corresponde a NeveAI.")
                print(
                    "PASS: backend proprio, frontend e configuracao HTTP; encerramento limpo."
                )
            elif browser:
                subprocess.run(["/usr/bin/open", url], check=True)
                print("Neve disponivel em " + url + ". Ctrl+C encerra este servidor.")
                proc.wait()
            else:
                import webview

                webview.settings["ALLOW_DOWNLOADS"] = True
                webview.settings["ALLOW_FILE_URLS"] = False
                webview.create_window(
                    "Neve", url, width=1100, height=800, min_size=(360, 420)
                )
                webview.start(
                    gui="cocoa",
                    private_mode=False,
                    storage_path=str(RUNTIME / "browser-state"),
                )
        finally:
            terminate_owned(proc)


class InstallerAPI:
    def __init__(self):
        self.lines = []
        self.running = False
        self.done = False
        self.error = ""
        self.lock = threading.Lock()

    def capabilities(self):
        apple_silicon = platform.machine() == "arm64"
        tools = apple_silicon and developer_tools_available()
        try:
            previous = json.loads(STATE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}
        if not isinstance(previous, dict):
            previous = {}
        return {"images": tools, "image_arch_supported": apple_silicon,
                "select_images": tools and previous.get("images", True),
                "select_music": previous.get("music", True)}

    def emit(self, line):
        with self.lock:
            self.lines.append(line)
            self.lines = self.lines[-200:]
        LOGS.mkdir(parents=True, exist_ok=True)
        with (LOGS / "install.log").open("a", encoding="utf-8") as output:
            output.write(line + "\n")

    def status(self):
        with self.lock:
            return {
                "running": self.running,
                "done": self.done,
                "error": self.error,
                "lines": self.lines.copy(),
            }

    def begin(self, images=True, music=True):
        if self.running:
            return False
        self.running = True
        self.done = False
        self.error = ""

        def work():
            try:
                install(bool(images), bool(music), self.emit)
                self.done = True
            except Exception as exc:
                self.error = str(exc)
                self.emit("ERRO: " + self.error)
            finally:
                self.running = False

        threading.Thread(target=work, daemon=False).start()
        return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["install", "start", "doctor"])
    parser.add_argument("--cli", action="store_true")
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--no-images", action="store_true")
    parser.add_argument("--no-music", action="store_true")
    parser.add_argument("--no-studio-assets", action="store_true", help="Skip optional model downloads in CLI smoke installations.")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--probe-native", action="store_true", help="Load and check installed native dependencies.")
    args = parser.parse_args()
    native_arch()
    if args.mode == "install" and not args.cli:
        import webview

        api = InstallerAPI()
        window = webview.create_window(
            "Instalar Neve - macOS",
            str(HERE / "installer.html"),
            js_api=api,
            width=680,
            height=550,
            min_size=(420, 400),
        )
        window.events.closing += lambda: not api.running
        webview.start(gui="cocoa")
    elif args.mode == "install":
        api = InstallerAPI()

        def emit(line):
            print(line, flush=True)
            api.emit(line)

        install(not args.no_images, not args.no_music, emit, studio_assets=not args.no_studio_assets)
    elif args.mode == "start":
        start(args.browser)
    else:
        print(
            json.dumps(
                {
                    "platform": platform.platform(),
                    "python": sys.version,
                    "installation": (
                        json.loads(STATE.read_text()) if STATE.exists() else None
                    ),
                    "data": str(RUNTIME / "data"),
                    "source_untouched": str(SOURCE),
                },
                indent=2,
            )
        )
        if args.smoke:
            start(smoke=True)
        if args.probe_native:
            with runtime_lock():
                probe_native_dependencies()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print("ERRO:", exc, file=sys.stderr)
        sys.exit(1)
