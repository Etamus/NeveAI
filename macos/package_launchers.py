"""Produce a transport archive with executable macOS permissions, even from Windows."""

from pathlib import Path
import plistlib
import zipfile

FILES = (
    ".gitattributes", ".gitignore", "README.md", "adapt.py", "align-model-chevron.ts", "bootstrap.sh",
    "build_launchers.py", "diagnosticar.command", "iniciar.command", "instalar.command",
    "cocoa_audio.py", "installer.html", "interface.css", "launch.sh", "manage.py",
    "native/host.m", "native_updates.py", "package_launchers.py",
    "prepare_media.py", "runtime_app.py", "test-native.sh", "test_macos.py",
)
APPS = ("Iniciar Neve.app", "Instalar Neve.app", "native/Neve.app")


def package(destination=None):
    root = Path(__file__).resolve().parent
    target = Path(destination) if destination else root / "Inicializadores-macOS.zip"
    paths = [root / name for name in FILES]
    for name in APPS:
        contents = root / name / "Contents"
        info = contents / "Info.plist"
        executable = plistlib.loads(info.read_bytes())["CFBundleExecutable"] if info.is_file() else ""
        if not executable or not (contents / "MacOS" / executable).is_file():
            raise FileNotFoundError(f"Inicializador incompleto: {name}")
        paths.extend(path for path in contents.rglob("*") if not path.is_dir())
    for path in paths:
        if not path.is_file() or path.resolve() != path:
            raise ValueError(f"Arquivo do instalador ausente ou nao local: {path}")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(paths):
            relative = path.relative_to(root)
            entry = zipfile.ZipInfo("macos/" + relative.as_posix())
            entry.create_system = 3
            executable = path.suffix in (".command", ".sh") or path.parent.name == "MacOS"
            entry.external_attr = (0o100755 if executable else 0o100644) << 16
            content = path.read_bytes()
            signed_xml = path.name in ("Info.plist", "CodeResources") and content.startswith(b"<?xml")
            if (executable and content.startswith(b"#!")) or signed_xml:
                content = content.replace(b"\r\n", b"\n")
            archive.writestr(entry, content, compress_type=zipfile.ZIP_DEFLATED)
    return target


if __name__ == "__main__":
    print(package())
