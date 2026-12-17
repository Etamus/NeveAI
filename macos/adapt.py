"""Changes apply only to the isolated macOS runtime snapshot, never to source files."""

import ast
import shutil
from pathlib import Path


HERE = Path(__file__).resolve().parent


def replace_once(path, old, new):
    source = path.read_text(encoding="utf-8")
    if source.count(old) != 1:
        raise RuntimeError(f"Contrato da interface macOS mudou: {path.name}")
    path.write_text(source.replace(old, new), encoding="utf-8")


def adapt_frontend(app):
    adapt_composer(app / "src/lib/components")
    adapt_sidebar(app / "src")
    utils = app / "src/lib/utils"
    utils.mkdir(parents=True, exist_ok=True)
    shutil.copy2(HERE / "align-model-chevron.ts", utils / "alignMacModelChevron.ts")
    # The backend owns /static. Serve this file alongside the frontend entry point.
    shutil.copy2(HERE / "interface.css", app / "static/neve-macos.css")
    replace_once(
        app / "src/app.html", "</head>",
        '\t<link rel="stylesheet" href="/neve-macos.css" />\n\t</head>',
    )
    replace_once(
        app / "src/lib/components/chat/Settings/Updates.svelte",
        "if (value.status === 'completed' && job.status !== 'completed')\n"
        "\t\t\t\t\tvoid getVersionUpdates(localStorage.token).catch(() => {});",
        "if (value.status === 'completed' && ['restarting', 'applying'].includes(job.status)) {\n"
        "\t\t\t\t\twindow.location.reload();\n"
        "\t\t\t\t\treturn;\n"
        "\t\t\t\t}",
    )
    component = app / "src/lib/components/chat/Artifacts.svelte"
    replace_once(component, """	const showFullScreen = async () => {
		if (fullscreen) await document.exitFullscreen?.();
		else await artifactPanel?.requestFullscreen?.().catch(() => {});
	};""", """	// Keep the existing iframe mounted while taking its panel into the top layer.
	const showFullScreen = (event?: MouseEvent) => {
		if (!artifactPanel) return;
		if (fullscreen) {
			if (artifactPanel.hasAttribute('popover')) artifactPanel.hidePopover();
			artifactPanel.removeAttribute('popover');
		} else if (typeof artifactPanel.showPopover === 'function') {
			artifactPanel.setAttribute('popover', 'auto');
			artifactPanel.showPopover();
		}
		fullscreen = !fullscreen;
		(event?.currentTarget as HTMLElement | undefined)?.focus({ preventScroll: true });
	};""")
    replace_once(
        component,
        '<svelte:document on:fullscreenchange={() => fullscreen = !!artifactPanel && document.fullscreenElement === artifactPanel} />',
        "<svelte:window on:keydown|capture={(event) => {\n"
        "\tif (event.key === 'Escape' && fullscreen && !addMenuOpen && !overflowMenuOpen) showFullScreen();\n"
        "}} />",
    )
    replace_once(
        component, "function closePanel() {",
        "function closePanel() {\n\t\tif (fullscreen) showFullScreen();",
    )
    replace_once(
        component, '\tid="artifacts-container"',
        '\tid="artifacts-container"\n\tdata-macos-expanded={fullscreen ? \'\' : undefined}\n'
        "\ton:toggle={(event) => {\n"
        "\t\tif ((event as ToggleEvent).newState === 'closed') {\n"
        "\t\t\tartifactPanel?.removeAttribute('popover');\n\t\t\tfullscreen = false;\n"
        "\t\t}\n\t}}",
    )
    replace_once(
        component,
        "aria-label={$i18n.t(fullscreen ? 'Restore view' : 'Expand')}",
        "type=\"button\"\n\t\t\t\t\t\t\taria-pressed={fullscreen}\n"
        "\t\t\t\t\t\t\taria-label={$i18n.t(fullscreen ? 'Restore view' : 'Expand')}",
    )


def adapt_composer(components):
    chat = components / "chat"
    selector = chat / "ModelSelector/Selector.svelte"
    body = selector.read_text(encoding="utf-8")
    start = body.index("\tlet modelChevronSize = 12;")
    end = body.index("\n\texport let id", start)
    body = body[:start] + body[end:]
    body = body.replace(
        "\timport { modelGridWheel }",
        "\timport { alignMacModelChevron } from '$lib/utils/alignMacModelChevron';\n"
        "\timport { modelGridWheel }",
    )
    start = body.index('\t\t\t<span class="flex min-w-0 flex-1 items-center gap-1.5 truncate">')
    end = body.index("\n\t\t</DropdownMenu.Trigger>", start)
    body = body[:start] + """\t\t\t<span use:alignMacModelChevron={selectedModel ? selectedModel.label : placeholder} class="flex min-w-0 flex-1 items-baseline gap-1.5">
				<span class="min-w-0 flex-1 truncate">{selectedModel ? selectedModel.label : placeholder}</span>
				{#if selectedModel || $mobile}
					<span data-macos-model-chevron aria-hidden="true" class="pointer-events-none shrink-0 text-gray-500 dark:text-gray-400">
						<ChevronDown className="size-3" pixelSize={12} />
					</span>
				{/if}
			</span>""" + body[end:]
    selector.write_text(body, encoding="utf-8")
    dropdown = components / "common/Dropdown.svelte"
    replace_once(dropdown, "export let closeOnOutsideClick = true;",
                 "export let closeOnOutsideClick = true;\n\texport let preventScroll = true;")
    replace_once(dropdown, "\t{closeOnOutsideClick}\n", "\t{closeOnOutsideClick}\n\t{preventScroll}\n")
    replace_once(chat / "MessageInput/InputMenu.svelte", 'triggerClassName="composer-more-trigger"',
                 'triggerClassName="composer-more-trigger"\n\tpreventScroll={false}')
    replace_once(
        chat / "MessageInput.svelte",
        'class="block -scale-x-100 transition-[filter] group-hover/token:brightness-110 motion-reduce:transition-none"',
        'class="block shrink-0 -scale-x-100"',
    )
    reasoning = chat / "MessageInput/ReasoningDropdown.svelte"
    replace_once(reasoning, "import Gauge from '$lib/components/icons/Gauge.svelte';",
                 "import Gauge from '$lib/components/icons/Gauge.svelte';\n"
                 "\timport ChevronDown from '$lib/components/icons/ChevronDownCompact.svelte';")
    body = reasoning.read_text(encoding="utf-8")
    start = body.index("\t\t<svg")
    end = body.index("\n\t</button>", start)
    body = body[:start] + (
        "\t\t<span data-macos-reasoning-chevron aria-hidden=\"true\" "
        "class=\"grid size-3.5 shrink-0 place-items-center transition-transform {show ? 'rotate-180' : ''}\">\n"
        "\t\t\t<ChevronDown className=\"size-3\" pixelSize={14} />\n\t\t</span>"
    ) + body[end:]
    reasoning.write_text(body, encoding="utf-8")
    replace_once(components / "NotificationToast.svelte", '\trole="status"\n',
                 '\trole="status"\n\tdata-macos-notification\n')


def adapt_sidebar(src):
    layout = src / "routes/(app)/+layout.svelte"
    replace_once(layout, "\timport { animateSidebarPane } from '$lib/utils/animateSidebarPane';\n", "")
    replace_once(
        layout, "\t\t\t<Sidebar />",
        "\t\t\t<div data-macos-sidebar-slot data-macos-sidebar-open={!$mobile ? $showSidebar : undefined}>\n"
        "\t\t\t\t<Sidebar />\n\t\t\t</div>",
    )
    body = layout.read_text(encoding="utf-8")
    layout.write_text(
        body.replace("\t\t\t\t\t\tuse:animateSidebarPane={$showSidebar && !$mobile}\n", ""),
        encoding="utf-8",
    )
    sidebar = src / "lib/components/layout/Sidebar.svelte"
    replace_once(sidebar, "{#if !$mobile && !$showSidebar}", "{#if !$mobile}")
    replace_once(
        sidebar, '\t\tid="sidebar"\n\t>\n\t\t<button',
        '\t\tid="sidebar"\n\t\tinert={$showSidebar}\n\t>\n\t\t<button',
    )
    navbar = src / "lib/components/chat/Navbar.svelte"
    replace_once(navbar, "{#if $mobile && !$showSidebar}", "{#if $mobile}")
    replace_once(
        navbar, '\t\t\t\t\t\tclass="chat-navbar-sidebar ',
        '\t\t\t\t\t\tinert={$showSidebar}\n'
        '\t\t\t\t\t\tclass:invisible={$showSidebar}\n'
        '\t\t\t\t\t\tclass="chat-navbar-sidebar ',
    )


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


def adapt_generators(app):
    routers = app / "backend/neveai/routers"
    for name, plans in (
        ("image_fast_generation.py", "[(True, False, True), (True, True, True)]"),
        ("image_quality_generation.py", "[(True, False, True, False), (True, True, True, False)]"),
    ):
        path = routers / name
        tree = MacComfy().visit(ast.parse(path.read_text(encoding="utf-8-sig")))
        assignment, = (
            node for node in ast.walk(tree) if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "plans" for target in node.targets)
        )
        assignment.value = ast.parse(plans, mode="eval").body
        if name == "image_fast_generation.py":
            install, = (
                node for node in ast.walk(tree)
                if isinstance(node, ast.AsyncFunctionDef) and node.name == "_install"
            )
            requirements, = (
                node for node in ast.walk(install) if isinstance(node, ast.List)
                and any(isinstance(item, ast.Constant) and item.value == "gguf>=0.17,<1" for item in node.elts)
            )
            requirements.elts.append(ast.Constant("numba>=0.61,<1"))
            revision, = (
                node for node in tree.body if isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == "RUNTIME_REVISION" for target in node.targets)
            )
            revision.value.value += "-macos"
            readiness, = (
                node for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name == "models_ready"
            )
            check, = (node for node in ast.walk(readiness) if isinstance(node, ast.comprehension))
            check.iter = ast.parse(
                "(*MODEL_ASSETS[1:], ('diffusion_models/' + GGUF_MODEL_FILE, GGUF_MODEL_BYTES, GGUF_MODEL_SHA256))",
                mode="eval",
            ).body
        ast.fix_missing_locations(tree)
        path.write_text(ast.unparse(tree) + "\n", encoding="utf-8")

    music = routers / "music_generation.py"
    replace_once(music, 'ACE_STEP_MODEL = "acestep-v15-xl-turbo"',
                 'ACE_STEP_MODEL = "acestep-v15-turbo"')
    replace_once(music, "if not self._generation_component_ready(checkpoints_dir / ACE_STEP_MODEL):",
                 "if ACE_STEP_MODEL not in common_components and not self._generation_component_ready(checkpoints_dir / ACE_STEP_MODEL):")
    replace_once(
        music,
        "await self._detect_recommended_lm_model() if use_music_lm else None",
        '"acestep-5Hz-lm-1.7B" if use_music_lm else None',
    )
    replace_once(music, '"ACESTEP_LM_BACKEND": "pt",',
                 '"ACESTEP_LM_BACKEND": "mlx",\n'
                 '                "ACESTEP_DEVICE": "mps",\n'
                 '                "ACESTEP_USE_FLASH_ATTENTION": "false",')
    replace_once(music, '"ACESTEP_LM_OFFLOAD_TO_CPU": "true",',
                 '"ACESTEP_LM_OFFLOAD_TO_CPU": "false",')
    replace_once(music, '"lm_backend": "pt"', '"lm_backend": "mlx"')

    mesh = routers / "model3d_generation.py"
    replace_once(
        mesh,
        'if os.name != "nt":\n            raise RuntimeError("Criar 3D requer Windows com GPU NVIDIA nesta instalacao.")',
        'if os.uname().machine != "arm64":\n            raise RuntimeError("Criar 3D requer Apple Silicon nesta instalacao.")',
    )
    replace_once(mesh, 'segmenter="pec"', 'segmenter="adaptive"')
    replace_once(mesh, '"--preview-method", "none", "--reserve-vram", "1.0"]',
                 '"--preview-method", "none", "--lowvram", "--reserve-vram", "1.0"]')
    replace_once(
        app / "backend/neveai/main.py",
        '"enable_model3d_generation": os.name == "nt" and app.state.config.ENABLE_STABLE_DIFFUSION,',
        '"enable_model3d_generation": os.uname().machine == "arm64" and app.state.config.ENABLE_STABLE_DIFFUSION,',
    )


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
                if call.func.id == "latest_compatible_release_tag":
                    edits.append((call, "_prepared_updates.llama_version(session, ssl=AIOHTTP_CLIENT_SESSION_SSL)"))
    if len(edits) != 2 or len({replacement for _, replacement in edits}) != 2:
        raise RuntimeError("Contrato de PreparedUpdates/versoes mudou; adaptacao interrompida.")
    for node, replacement in edits:
        original = ast.get_source_segment(source, node)
        if source.count(original) != 1:
            raise RuntimeError("Contrato ambiguo no atualizador.")
        source = source.replace(original, replacement)
    path.write_text(source, encoding="utf-8")


def adapt_snapshot(app: Path):
    adapt_frontend(app)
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
    adapt_generators(app)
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
