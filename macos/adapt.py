"""Changes apply only to the isolated macOS runtime snapshot, never to source files."""

import ast
from pathlib import Path


class MacComfy(ast.NodeTransformer):
    def visit_If(self, node):
        if ast.unparse(node.test) == "os.name != 'nt'" and any(
            isinstance(child, ast.Constant)
            and isinstance(child.value, str)
            and "requer Windows" in child.value
            for child in ast.walk(node)
        ):
            node.test = ast.parse("os.uname().machine != 'arm64'", mode="eval").body
        return self.generic_visit(node)

    def visit_Constant(self, node):
        if isinstance(node.value, str):
            if node.value in ("https://download.pytorch.org/whl/cu130", "https://download.pytorch.org/whl/cpu"):
                node.value = "https://pypi.org/simple"
            elif "requer Windows nesta instalacao" in node.value:
                node.value = node.value.replace("requer Windows", "requer Apple Silicon com MPS")
            elif "assert torch.cuda.is_available(), 'CUDA indisponivel'" in node.value:
                node.value = node.value.replace(
                    "assert torch.cuda.is_available(), 'CUDA indisponivel'",
                    "assert torch.backends.mps.is_available(), 'MPS indisponivel neste Mac'",
                )
        return node


def adapt_updater(path):
    # Bind the existing authenticated routes to the native manager. Keep main.py
    # otherwise verbatim, including the version response and its offline fallback.
    source = path.read_text(encoding="utf-8-sig")
    tree = ast.parse(source)
    edits = []
    for node in tree.body:
        if (isinstance(node, ast.ImportFrom) and node.module == "neveai.utils.prepared_updates"
                and [alias.name for alias in node.names] == ["PreparedUpdates"]):
            edits.append((node, "from neve_macos_updates import NativeUpdates as PreparedUpdates"))
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "get_app_latest_release_version":
            for call in ast.walk(node):
                if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                    continue
                if call.func.id == "get_github_latest_release_tag" and any(
                    isinstance(arg, ast.Constant) and arg.value == "Etamus/NeveAI" for arg in call.args
                ):
                    edits.append((call, "anyio.to_thread.run_sync(_prepared_updates.project_version)"))
                elif call.func.id == "latest_compatible_release_tag":
                    edits.append((call, "_prepared_updates.llama_version(session, ssl=AIOHTTP_CLIENT_SESSION_SSL)"))
    if len(edits) != 3 or len({replacement for _, replacement in edits}) != 3:
        raise RuntimeError("Contrato de PreparedUpdates/versoes mudou; adaptacao interrompida.")
    for node, replacement in edits:
        original = ast.get_source_segment(source, node)
        if source.count(original) != 1:
            raise RuntimeError("Contrato ambiguo no atualizador.")
        source = source.replace(original, replacement)
    path.write_text(source, encoding="utf-8")


def adapt_snapshot(app: Path):
    # A downloaded project has no Git metadata. Apple's git stub opens an
    # installation dialog on Macs without developer tools, even for a web build.
    config = app / "svelte.config.js"
    if config.is_file():
        content = config.read_text(encoding="utf-8")
        content = content.replace(
            "child_process.execSync('git rev-parse HEAD').toString().trim()",
            "JSON.parse(fs.readFileSync(new URL('./package.json', import.meta.url), 'utf8')).version",
        )
        config.write_text(content, encoding="utf-8")
    for name in ("image_fast_generation.py", "image_quality_generation.py"):
        path = app / "backend/neveai/routers" / name
        tree = MacComfy().visit(ast.parse(path.read_text(encoding="utf-8-sig")))
        ast.fix_missing_locations(tree)
        path.write_text(ast.unparse(tree) + "\n", encoding="utf-8")
    adapt_updater(app / "backend/neveai/main.py")
    path = app / "backend/neveai/routers/llamacpp.py"
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    memory = ast.parse("""
def _get_vram_info():
    import platform
    ram = _get_system_ram_info()
    total, used, free = ram["total"], ram["used"], ram["free"]
    unified = platform.machine() == 'arm64'
    gpu = {'index': 0, 'name': 'Apple Silicon - memoria unificada' if unified else 'Memoria RAM (CPU)',
           'total': total, 'used': used, 'free': free,
           'total_human': _human_size(total), 'used_human': _human_size(used), 'free_human': _human_size(free)}
    return dict(gpu, available=unified and ram["available"], source='unified-memory' if unified else 'system-memory',
                ram=ram, gpus=[gpu] if unified and ram["available"] else [])
""").body[0]
    found = False
    for index, node in enumerate(tree.body):
        if isinstance(node, ast.FunctionDef) and node.name == memory.name:
            tree.body[index] = memory
            found = True
    if not found:
        raise RuntimeError(
            "Contrato de memoria do llama.cpp mudou; adaptacao interrompida."
        )
    path.write_text(ast.unparse(tree) + "\n", encoding="utf-8")
    component = app / "src/lib/components/chat/UnifiedModels.svelte"
    content = component.read_text(encoding="utf-8")
    if ">VRAM</span>" not in content:
        raise RuntimeError(
            "Contrato do indicador de memoria mudou; adaptacao interrompida."
        )
    component.write_text(
        content.replace(">VRAM</span>", ">{$i18n.t('Memory')}</span>"), encoding="utf-8"
    )
