<script lang="ts">
	import '$lib/utils/codemirror';
	import { basicSetup, EditorView } from 'codemirror';
	import { EditorState, Compartment } from '@codemirror/state';
	import { keymap } from '@codemirror/view';
	import { indentWithTab } from '@codemirror/commands';
	import { html as htmlLang } from '@codemirror/lang-html';
	import { javascript } from '@codemirror/lang-javascript';
	import { oneDark } from '@codemirror/theme-one-dark';
	import { indentUnit } from '@codemirror/language';
	import { onMount, getContext, createEventDispatcher, flushSync } from 'svelte';
	import { get } from 'svelte/store';
	import type { I18nStore } from '$lib/i18n';
	const i18n = getContext<I18nStore>('i18n');
	const dispatch = createEventDispatcher();

	import {
		artifactCode,
		artifactGenerating,
		artifactSelection,
		settings,
		showArtifacts,
		showControls,
		artifactContents
	} from '$lib/stores';
	import { copyToClipboard } from '$lib/utils';

	import XMark from '../icons/XMark.svelte';
	import ArrowsPointingOut from '../icons/ArrowsPointingOut.svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import SvgPanZoom from '../common/SVGPanZoom.svelte';
	import CodeBracket from '../icons/CodeBracket.svelte';
	import { DropdownMenu } from 'bits-ui';
	import ChevronDown from '../icons/ChevronDown.svelte';
	import { RotateCw } from '@lucide/svelte';
	import { fade } from 'svelte/transition';
	import { artifactDisplayName, artifactOwnerId } from '$lib/utils/artifactResults';
	import ArtifactPreview from './ArtifactPreview.svelte';
	import { maxEditFileBytes, previewEditTarget, type ArtifactEditTarget } from '$lib/utils/artifactEditRequest';

	import { observeArtifactPanel } from '$lib/utils/artifacts/activity';
	import type { ArtifactResult } from '$lib/utils/artifactResults';
	import { downloadArtifact as saveArtifact } from '$lib/utils/artifactPreview';
	export let overlay = false;
	export let repairEnabled = false;
	export let sendRepair: ((source: ArtifactResult, diagnostic: string, target: ArtifactEditTarget) => void) | undefined = undefined;

	let contents: ArtifactResult[] = [];
	let sourceContents: ArtifactResult[] = [];
	let selectedContentIdx = 0;
	let activeTab: 'preview' | 'code' = 'preview';

	let copied = false;
	let iframeElement: HTMLIFrameElement;
	let artifactPanel: HTMLDivElement;
	let fullscreen = false;
	const panelTooltip = { appendTo: () => artifactPanel, placement: 'bottom' as const };

	let menuOpen = false;
	let previewRevision = 0;
	function selectPanelAction(action: string) {
		menuOpen = false;
		flushSync();
		if (action === 'Refresh') previewRevision++;
		else activeTab = action === 'Code' ? 'code' : 'preview';
	}
	$: currentContent = contents[selectedContentIdx];
	$: panelActions = activeTab === 'code' ? ['Preview'] : ['Code', 'Refresh'];
	// Build the raw code shown in the editor from the separate parts
	function getRawCode(item: typeof currentContent): string {
		if (!item) return '';
		if (item.files?.length) return item.files.find(file => file.path === (item.generatedFile?.path ?? item.entry))?.content ?? item.content;
		if (item.type === 'svg') return item.content;
		if (item.rawHtml !== undefined) {
			let parts: string[] = [];
			if (item.rawHtml) parts.push(item.rawHtml);
			if (item.rawCss) parts.push(`${'<'}style>\n${item.rawCss}\n${'<'}/style>`);
			if (item.rawJs) parts.push(`${'<'}script>\n${item.rawJs}\n${'<'}/script>`);
			return parts.join('\n\n');
		}
		return item.content;
	}

	// Rebuild the full wrapped HTML from raw parts
	function buildWrappedContent(rawHtml: string, rawCss: string, rawJs: string): string {
		return `<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    ${'<'}style>
        body { background-color: white; }
        ${rawCss}
    ${'<'}/style>
</head>
<body>
    ${rawHtml}
    ${'<'}script>
        ${rawJs}
    ${'<'}/script>
</body>
</html>`;
	}

	// Parse raw editor code back into html/css/js parts
	function parseRawCode(code: string): { html: string; css: string; js: string } {
		let css = '';
		let js = '';
		let html = code;
		// Extract <style> blocks
		html = html.replace(new RegExp('<style[^>]*>([\\s\\S]*?)<\\/style>', 'gi'), (_, content) => {
			css += content.trim() + '\n';
			return '';
		});
		// Extract <script> blocks
		html = html.replace(new RegExp('<script[^>]*>([\\s\\S]*?)<\\/script>', 'gi'), (_, content) => {
			js += content.trim() + '\n';
			return '';
		});
		return { html: html.trim(), css: css.trim(), js: js.trim() };
	}

	// CodeMirror editor state
	let codeEditor: EditorView | null = null;
	let editorTheme = new Compartment();
	let editorLanguage = new Compartment();
	let editorLanguageKey = '';
	let editorIsSource = false;
	const editorSyntax = () => {
		const language = currentContent?.files?.find(file => file.path === (currentContent.generatedFile?.path ?? currentContent.entry))?.language ?? 'html';
		return ['js', 'jsx', 'ts', 'tsx'].includes(language) ? javascript({ jsx: true, typescript: ['ts', 'tsx'].includes(language) }) : htmlLang();
	};

	// Sync editor content when currentContent changes externally (new version from AI, index switch)
	$: if (codeEditor && currentContent) {
		if (editorLanguageKey !== currentContent.entry) {
			editorLanguageKey = currentContent.entry;
			codeEditor.dispatch({ effects: editorLanguage.reconfigure(editorSyntax()) });
		}
		if (editorIsSource) {
			editorIsSource = false;
		} else {
			const incoming = getRawCode(currentContent);
			const curr = codeEditor.state.doc.toString();
			if (curr !== incoming) {
				codeEditor.dispatch({ changes: { from: 0, to: curr.length, insert: incoming } });
			}
		}
	}

	// Svelte action: mount CodeMirror into the given div
	function initEditor(node: HTMLElement) {
		const isDark = document.documentElement.classList.contains('dark');

		codeEditor = new EditorView({
			state: EditorState.create({
				doc: getRawCode(contents[selectedContentIdx]),
				extensions: [
					basicSetup,
					keymap.of([indentWithTab]),
					indentUnit.of('\t'),
					editorLanguage.of(editorSyntax()),
					editorTheme.of(isDark ? oneDark : []),
					EditorView.theme({
						'&': { height: '100%', fontSize: '13px' },
						'.cm-scroller': {
							overflow: 'auto',
							fontFamily: 'ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,"Liberation Mono","Courier New",monospace'
						},
						'.cm-content': { minHeight: '100%' },
					}),
					EditorView.updateListener.of((update) => {
						if (update.docChanged) {
							editorIsSource = true;
							const newRawCode = update.state.doc.toString();
							const item = contents[selectedContentIdx];
							if (item.files?.length) {
								contents[selectedContentIdx] = { ...item, live: false, files: item.files.map(file => file.path === (item.generatedFile?.path ?? item.entry) ? { ...file, content: newRawCode } : file) };
							} else if (item.type === 'svg' || item.generatedFile) {
								contents[selectedContentIdx] = { ...item, content: newRawCode };
							} else {
								const parsed = parseRawCode(newRawCode);
								contents[selectedContentIdx] = {
									...item,
									rawHtml: parsed.html,
									rawCss: parsed.css,
									rawJs: parsed.js,
									content: buildWrappedContent(parsed.html, parsed.css, parsed.js)
								};
							}
							contents = contents;
						}
					}),
				]
			}),
			parent: node
		});

		// Keep in sync with dark mode toggle
		const observer = new MutationObserver(() => {
			const dark = document.documentElement.classList.contains('dark');
			codeEditor?.dispatch({ effects: editorTheme.reconfigure(dark ? oneDark : []) });
		});
		observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });

		return {
			destroy() {
				observer.disconnect();
				codeEditor?.destroy();
				codeEditor = null;
			}
		};
	}

	const showFullScreen = async () => {
		if (fullscreen) await document.exitFullscreen?.();
		else await artifactPanel?.requestFullscreen?.().catch(() => {});
	};

	const downloadArtifact = () => {
		void saveArtifact(contents[selectedContentIdx]);
	};

	onMount(() => {
		const unsubscribeArtifactCode = artifactCode.subscribe((value) => {
			if (contents && value) {
				const selectedId = get(artifactSelection);
				const codeIdx = selectedId ? contents.findIndex(content => content.id === selectedId) : contents.findIndex((content) => content.content.includes(value));
				selectedContentIdx = codeIdx !== -1 ? codeIdx : 0;
			}
		});

		const unsubscribeArtifactContents = artifactContents.subscribe((value) => {
			const newContents = (value ?? []).map(entry => {
				const source = sourceContents.find(source => source.id === entry.id);
				return entry === source ? contents.find(local => local.id === entry.id) ?? entry : entry;
			});
			const started = newContents.findLast(entry => entry.live && !sourceContents.some(previous => previous.id === entry.id && previous.live));
			sourceContents = value ?? [];
			if (started) {
				artifactSelection.set(started.id);
				artifactCode.set(null);
			}
			const selectedId = get(artifactSelection);
			const requestedCode = get(artifactCode);
			const requestedIndex = selectedId
				? newContents.findIndex(content => content.id === selectedId)
				: requestedCode ? newContents.findIndex((content) => content.content.includes(requestedCode)) : -1;

			if (newContents.length === 0) {
				showControls.set(false);
				showArtifacts.set(false);
				selectedContentIdx = 0;
			} else if (requestedIndex !== -1) {
				selectedContentIdx = requestedIndex;
			} else if (newContents.length > contents.length) {
				selectedContentIdx = newContents.length - 1;
			} else {
				// Clamp index when switching to a chat with fewer versions
				selectedContentIdx = Math.min(selectedContentIdx, newContents.length - 1);
			}

			contents = newContents;
		});

		return () => {
			unsubscribeArtifactCode();
			unsubscribeArtifactContents();
		};
	});
</script>

<svelte:document on:fullscreenchange={() => fullscreen = !!artifactPanel && document.fullscreenElement === artifactPanel} />
<div
	bind:this={artifactPanel}
	class="w-full h-full relative flex flex-col bg-white dark:bg-gray-850 overflow-hidden"
	id="artifacts-container"
	use:observeArtifactPanel
>
	{#if contents.length > 0}
		<!-- ── Toolbar: tabs + actions + close ──────────────────── -->
		<div
			class="file-preview-header h-12 shrink-0 border-b border-gray-100 bg-white dark:border-gray-800 dark:bg-gray-900"
		>
			<div class="min-w-0 flex-1">
				<DropdownMenu.Root bind:open={menuOpen} closeOnItemClick={false} portal={artifactPanel}>
					<DropdownMenu.Trigger data-artifact-menu class="flex max-w-full items-center gap-1.5 rounded-md px-2 py-1.5 text-sm text-gray-800 hover:bg-black/5 dark:text-gray-200 dark:hover:bg-white/5">
						<span class="min-w-0 truncate">{currentContent ? artifactDisplayName(currentContent) : ''}</span>
						<span class="shrink-0 transition-transform duration-150 {menuOpen ? 'rotate-180' : ''}"><ChevronDown className="size-3" /></span>
					</DropdownMenu.Trigger>
					<DropdownMenu.Content align="start" sideOffset={4} inTransition={fade} inTransitionConfig={{duration:100}} class="z-50 min-w-36 select-none rounded-md border border-gray-100 bg-white p-1 shadow-md dark:border-gray-800 dark:bg-gray-850 dark:text-white">
						{#each panelActions as action}
							<DropdownMenu.Item class="flex cursor-pointer items-center gap-2 rounded-sm px-3 py-1.5 text-sm data-[highlighted]:bg-gray-100 dark:data-[highlighted]:bg-gray-800" on:click={() => selectPanelAction(action)}>
								{#if action === 'Preview'}<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" class="size-4" aria-hidden="true"><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="2.6"/></svg>
								{:else if action === 'Code'}<CodeBracket className="size-4" />{:else}<RotateCw size={16} strokeWidth={1.6} aria-hidden="true" />{/if}
								{$i18n.t(action)}
							</DropdownMenu.Item>
						{/each}
					</DropdownMenu.Content>
				</DropdownMenu.Root>
			</div>
			<!-- Right side: action buttons + close -->
			<div class="flex shrink-0 items-center gap-1">
				<!-- Download -->
				<Tooltip tippyOptions={panelTooltip} content={$i18n.t('Download')}>
					<button
						aria-label={$i18n.t('Download')}
						class="p-2 rounded-lg transition
						       text-gray-500 dark:text-gray-400
						       hover:bg-gray-200/70 dark:hover:bg-gray-700/70
						       hover:text-gray-900 dark:hover:text-gray-100"
						on:click={downloadArtifact}
					>
						<svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="2" stroke="currentColor" class="size-[18px]"><path stroke-linecap="round" stroke-linejoin="round" d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2M7 11l5 5 5-5M12 4v12"/></svg>
					</button>
				</Tooltip>

				<!-- Copy (icon only, somente na aba código) -->
				{#if activeTab === 'code'}
				<Tooltip tippyOptions={panelTooltip} content={copied ? $i18n.t('Copiado!') : $i18n.t('Copy')}>
					<button
						aria-label={copied ? $i18n.t('Copiado!') : $i18n.t('Copy')}
						class="p-2 rounded-lg transition
						       text-gray-500 dark:text-gray-400
						       hover:bg-gray-200/70 dark:hover:bg-gray-700/70
						       hover:text-gray-900 dark:hover:text-gray-100"
						on:click={() => {
							copyToClipboard(getRawCode(contents[selectedContentIdx]));
							copied = true;
							setTimeout(() => { copied = false; }, 2000);
						}}
					>
						{#if copied}
							<svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="2" stroke="currentColor" class="size-[18px]"><path stroke-linecap="round" stroke-linejoin="round" d="M4.5 12.75l6 6 9-13.5" /></svg>
						{:else}
							<svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="2" stroke="currentColor" class="size-[18px]"><path stroke-linecap="round" stroke-linejoin="round" d="M15.666 3.888A2.25 2.25 0 0 0 13.5 2.25h-3c-1.03 0-1.9.693-2.166 1.638m7.332 0c.055.194.084.4.084.612v0a.75.75 0 0 1-.75.75H9.75a.75.75 0 0 1-.75-.75v0c0-.212.03-.418.084-.612m7.332 0c.646.049 1.288.11 1.927.184 1.1.128 1.907 1.077 1.907 2.185V19.5a2.25 2.25 0 0 1-2.25 2.25H6.75A2.25 2.25 0 0 1 4.5 19.5V6.257c0-1.108.806-2.057 1.907-2.185a48.208 48.208 0 0 1 1.927-.184" /></svg>
						{/if}
					</button>
				</Tooltip>
				{/if}

				<!-- Fullscreen (iframe only, somente na aba preview) -->
				{#if currentContent?.type === 'iframe' && activeTab === 'preview'}
					<Tooltip tippyOptions={panelTooltip} content={$i18n.t(fullscreen ? 'Restore view' : 'Expand')}>
						<button
							aria-label={$i18n.t(fullscreen ? 'Restore view' : 'Expand')}
							class="p-2 rounded-lg transition
							       text-gray-500 dark:text-gray-400
							       hover:bg-gray-200/70 dark:hover:bg-gray-700/70
							       hover:text-gray-900 dark:hover:text-gray-100"
							on:click={showFullScreen}
						>
							<ArrowsPointingOut inward={fullscreen} className="size-[18px]" />
						</button>
					</Tooltip>
				{/if}

				<!-- Close -->
				<Tooltip tippyOptions={panelTooltip} content={$i18n.t('Close')}>
					<button data-window-close
						aria-label={$i18n.t('Close')}
						class="p-2 rounded-lg transition
						       text-gray-500 dark:text-gray-400
						       hover:bg-gray-200/70 dark:hover:bg-gray-700/70
						       hover:text-gray-900 dark:hover:text-gray-100"
						on:click={() => {
							dispatch('close');
							showControls.set(false);
							showArtifacts.set(false);
						}}
					>
						<XMark className="size-[18px]" />
					</button>
				</Tooltip>
			</div>
		</div>
	{/if}

	<!-- ── Content area ────────────────────────────────────────── -->
	<div class="flex-1 w-full min-h-0 overflow-hidden relative">
		{#if overlay}
			<div class="absolute inset-0 z-10"></div>
		{/if}
		{#if contents.length > 0}
			{#if activeTab === 'preview'}
				<!-- Preview tab -->
				{#if currentContent?.type === 'iframe' || currentContent?.generatedFile}
					{#key previewRevision}
						<ArtifactPreview artifact={currentContent} on:interact={() => menuOpen = false} requestedCode={$artifactCode} running={$artifactGenerating} bind:iframeElement allowForms={$settings?.iframeSandboxAllowForms ?? false}>
							<svelte:fragment slot="runtimeError" let:source let:diagnostic let:stackSymbols>
								{#if sendRepair && source === currentContent && sourceContents.some(item => item.id === source.id)}
									{@const target = previewEditTarget(source, artifactOwnerId(source))}
									{@const hints = stackSymbols.filter(name => target.source.includes(name))}
									<!-- Keep the pane's document-level drag overlay out of this click. -->
									<button type="button" disabled={!repairEnabled || new Blob([target.source]).size > maxEditFileBytes} class="mt-1 flex w-fit items-center gap-1.5 rounded-md px-2 py-1 font-medium text-gray-700 dark:text-gray-200 enabled:hover:bg-black/5 dark:enabled:hover:bg-white/10 focus-visible:outline focus-visible:outline-1 disabled:opacity-50"
										on:mousedown|stopPropagation
										on:click={() => sendRepair?.(source, diagnostic, hints.length ? {...target, stack_symbols:hints} : target)}>
										<svg width="14" height="14" viewBox="0 0 1024 1024" fill="currentColor" aria-hidden="true"><path d="M619.52 137.856a42.709333 42.709333 0 0 1 59.306667 11.178667c2.304 3.370667 5.845333 8.149333 33.28 39.594666 23.850667 27.306667 68.053333 77.909333 94.762666 108.373334 26.197333 29.909333 34.986667 39.808 41.344 47.488 9.130667 11.093333 16.213333 22.186667 20.352 34.218666a81.066667 81.066667 0 0 1 4.181334 29.653334c-0.426667 16.597333-9.045333 30.250667-15.061334 39.978666-8.789333 14.122667-23.722667 35.285333-53.376 68.266667-29.184 32.426667-73.045333 76.672-117.930666 122.368a42.666667 42.666667 0 0 1-60.885334-59.818667c45.781333-46.592 87.808-89.002667 115.328-119.594666 13.184-14.634667 22.613333-26.282667 29.610667-35.328l-42.538667 0.597333c-77.568 0.981333-231.381333 3.029333-318.890666 5.461333-87.808 2.474667-101.546667 5.290667-109.653334 6.954667-11.648 2.346667-22.016 10.026667-45.610666 40.96-1.109333 1.493333-2.346667 2.730667-3.968 10.453333-2.133333 9.856-3.968 26.282667-6.144 57.514667-4.266667 61.098667-7.765333 170.282667-9.002667 231.808-1.237333 61.269333 0 68.650667 1.28 77.994667a42.666667 42.666667 0 0 1-84.608 11.178666c-2.133333-16.085333-3.2-28.8-1.962667-90.88 1.28-61.866667 4.778667-172.8 9.173334-235.989333 4.096-59.306667 7.552-87.808 27.306666-113.749333 22.698667-29.781333 50.218667-63.573333 96.554667-72.96 16.042667-3.242667 36.352-6.101333 124.245333-8.533334 88.32-2.474667 242.858667-4.522667 320.128-5.546666l3.882667-0.042667-82.773333-94.634667c-26.538667-30.378667-33.749333-39.253333-39.509334-47.616a42.709333 42.709333 0 0 1 11.178667-59.349333z"/></svg>{$i18n.t('Send for correction')}
									</button>
								{/if}
							</svelte:fragment>
						</ArtifactPreview>
					{/key}
				{:else if currentContent?.type === 'svg'}
					{#key previewRevision}<SvgPanZoom
						className="w-full h-full max-h-full overflow-hidden"
						svg={currentContent.content}
					/>{/key}
				{/if}
			{:else}
				<!-- Code tab: CodeMirror editor (line numbers, editable, live preview) -->
				<div class="w-full h-full overflow-hidden" use:initEditor></div>
			{/if}
		{:else}
			<div class="flex items-center justify-center h-full">
				<div class="flex flex-col items-center gap-2 text-gray-400 dark:text-gray-600">
					<CodeBracket className="size-10 opacity-40" />
					<span class="text-sm font-medium">{$i18n.t('No HTML, CSS, or JavaScript content found.')}</span>
				</div>
			</div>
		{/if}
	</div>
</div>
