<script lang="ts">
	import '$lib/utils/codemirror';
	import { basicSetup, EditorView } from 'codemirror';
	import { EditorState, Compartment, Annotation } from '@codemirror/state';
	import { keymap } from '@codemirror/view';
	import { indentWithTab } from '@codemirror/commands';
	import { html as htmlLang } from '@codemirror/lang-html';
	import { javascript } from '@codemirror/lang-javascript';
	import { oneDark } from '@codemirror/theme-one-dark';
	import { indentUnit } from '@codemirror/language';
	import { onMount, getContext, createEventDispatcher } from 'svelte';
	import { get } from 'svelte/store';
	import type { I18nStore } from '$lib/i18n';
	const i18n = getContext<I18nStore>('i18n');
	const dispatch = createEventDispatcher();

	import {
		artifactOpenRequest,
		artifactGenerating,
		artifactSelection,
		openArtifactIds,
		settings,
		showArtifacts,
		showControls,
		artifactContents
	} from '$lib/stores';
	import { copyToClipboard } from '$lib/utils';
	import CopyButton from '$lib/components/common/CopyButton.svelte';

	import XMark from '../icons/XMark.svelte';
	import ArrowsPointingOut from '../icons/ArrowsPointingOut.svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import SvgPanZoom from '../common/SVGPanZoom.svelte';
	import CodeBracket from '../icons/CodeBracket.svelte';
	import ArtifactPreview from './ArtifactPreview.svelte';
	import ArtifactTabs from './ArtifactTabs.svelte';

	import { observeArtifactPanel } from '$lib/utils/artifacts/activity';
	import { savedArtifactChoices, type ArtifactResult } from '$lib/utils/artifactResults';
	import { moveArtifactTab, type ArtifactTab } from '$lib/utils/artifacts/tabs';
	import { downloadArtifact as saveArtifact, openArtifactPreview } from '$lib/utils/artifactPreview';
	import { fetchEditFile } from '$lib/utils/artifactEditRequest';
	import { toast } from 'svelte-sonner';
	export let overlay = false;
	export let history: any;

	let contents: ArtifactResult[] = [];
	let sourceContents: ArtifactResult[] = [];
	let tabs: ArtifactTab[] = [];
	let activeKey: string | null = null;
	$: publishOpenArtifacts(tabs);
	function publishOpenArtifacts(tabs: ArtifactTab[]) {
		const next = new Set(tabs.map(tab => tab.artifactId));
		const previous = get(openArtifactIds);
		if (next.size !== previous.size || [...next].some(id => !previous.has(id))) openArtifactIds.set(next);
	}
	$: activeTab = tabs.find(tab => tab.key === activeKey);
	$: currentContent = contents.find(item => item.id === activeTab?.artifactId);
	let previewOrder: string[] = [];
	function retainPreviewOrder(open: ArtifactTab[]) {
		const keys = new Set(open.filter(tab => tab.kind === 'preview').map(tab => tab.key));
		// Moving an iframe in the DOM can reload it; tab order is only visual.
		previewOrder = [...previewOrder.filter(key => keys.delete(key)), ...keys];
	}
	$: retainPreviewOrder(tabs);
	$: previews = previewOrder.flatMap(key => {
		const tab = tabs.find(tab => tab.key === key);
		const artifact = contents.find(item => item.id === tab?.artifactId);
		return tab && artifact ? [{ tab, artifact }] : [];
	});

	let artifactPanel: HTMLDivElement;
	let fullscreen = false;
	const panelTooltip = { appendTo: () => artifactPanel, placement: 'bottom' as const };

	let addMenuOpen = false;
	let overflowMenuOpen = false;
	function closeMenus() {
		addMenuOpen = false;
		overflowMenuOpen = false;
	}
	let pendingRead: AbortController | null = null;
	$: saved = history?.messages ? savedArtifactChoices(history, new Set(($artifactContents ?? []).map(item => item.id))) : [];
	async function openSaved(item: ReturnType<typeof savedArtifactChoices>[number]) {
		selectTab(activeKey);
		const request = pendingRead = new AbortController();
		try {
			const source = await fetchEditFile(item.fileId, item.filename, AbortSignal.any([request.signal, AbortSignal.timeout(15000)]));
			if (!request.signal.aborted) {
				pendingRead = null;
				openArtifactPreview(item.read(source), history);
			}
		} catch {
			if (!request.signal.aborted) toast.error($i18n.t('This file could not be read as bounded UTF-8 text.'));
		} finally {
			if (pendingRead === request) pendingRead = null;
		}
	}
	function selectTab(key: string | null) {
		pendingRead?.abort();
		pendingRead = null;
		closeMenus();
		activeKey = key;
		artifactSelection.set(tabs.find(tab => tab.key === key)?.artifactId ?? null);
	}

	function openTab(id: string, kind: ArtifactTab['kind'] = 'preview', code: string | null = null) {
		if (!contents.some(item => item.id === id)) return;
		const key = `${kind}:${id}`;
		if (!tabs.some(tab => tab.key === key)) tabs = [...tabs, { key, artifactId: id, kind, code }];
		else if (kind === 'preview') tabs = tabs.map(tab => tab.key === key && tab.code !== code ? { ...tab, code } : tab);
		selectTab(key);
	}

	function closeTab(key: string) {
		const index = tabs.findIndex(tab => tab.key === key);
		if (index === -1) return;
		tabs = tabs.filter(tab => tab.key !== key);
		if (!tabs.length) closePanel();
		else if (key === activeKey) selectTab((tabs[index] ?? tabs[index - 1]).key);
	}
	function closePanel() {
		selectTab(null);
		tabs = [];
		artifactOpenRequest.set(null);
		showArtifacts.set(false);
		showControls.set(false);
		dispatch('close');
	}
	function moveTab(key: string, target: string, after: boolean) {
		tabs = moveArtifactTab(tabs, key, target, after);
	}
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
	let editorItem: ArtifactResult | undefined;
	const syncEditor = Annotation.define<boolean>();
	const editorSyntax = (item: ArtifactResult) => {
		const language = item.files?.find(file => file.path === (item.generatedFile?.path ?? item.entry))?.language ?? 'html';
		return ['js', 'jsx', 'ts', 'tsx'].includes(language) ? javascript({ jsx: true, typescript: ['ts', 'tsx'].includes(language) }) : htmlLang();
	};

	$: if (codeEditor && editorItem && currentContent?.id === editorItem.id && currentContent !== editorItem) {
		const languageChanged = currentContent.entry !== editorItem.entry;
		editorItem = currentContent;
		if (languageChanged) codeEditor.dispatch({ effects: editorLanguage.reconfigure(editorSyntax(currentContent)) });
		const incoming = getRawCode(currentContent);
		const curr = codeEditor.state.doc.toString();
		if (curr !== incoming) {
			codeEditor.dispatch({ changes: { from: 0, to: curr.length, insert: incoming }, annotations: syncEditor.of(true) });
		}
	}

	// Svelte action: mount CodeMirror into the given div
	function initEditor(node: HTMLElement, initial: ArtifactResult) {
		const isDark = document.documentElement.classList.contains('dark');
		editorItem = initial;

		const editor = new EditorView({
			state: EditorState.create({
				doc: getRawCode(initial),
				extensions: [
					basicSetup,
					keymap.of([indentWithTab]),
					indentUnit.of('\t'),
					editorLanguage.of(editorSyntax(initial)),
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
						if (update.docChanged && !update.transactions.some(transaction => transaction.annotation(syncEditor))) {
							const newRawCode = update.state.doc.toString();
							const index = contents.findIndex(entry => entry.id === initial.id);
							if (index === -1) return;
							const item = contents[index];
							if (item.files?.length) {
								contents[index] = { ...item, live: false, files: item.files.map(file => file.path === (item.generatedFile?.path ?? item.entry) ? { ...file, content: newRawCode } : file) };
							} else if (item.type === 'svg' || item.generatedFile) {
								contents[index] = { ...item, content: newRawCode };
							} else {
								const parsed = parseRawCode(newRawCode);
								contents[index] = {
									...item,
									rawHtml: parsed.html,
									rawCss: parsed.css,
									rawJs: parsed.js,
									content: buildWrappedContent(parsed.html, parsed.css, parsed.js)
								};
							}
							editorItem = contents[index];
						}
					}),
				]
			}),
			parent: node
		});
		codeEditor = editor;

		// Keep in sync with dark mode toggle
		const observer = new MutationObserver(() => {
			const dark = document.documentElement.classList.contains('dark');
			editor.dispatch({ effects: editorTheme.reconfigure(dark ? oneDark : []) });
		});
		observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });

		return {
			destroy() {
				observer.disconnect();
				editor.destroy();
				if (codeEditor === editor) {
					codeEditor = null;
					editorItem = undefined;
				}
			}
		};
	}

	const showFullScreen = async () => {
		if (fullscreen) await document.exitFullscreen?.();
		else await artifactPanel?.requestFullscreen?.().catch(() => {});
	};

	const downloadArtifact = () => {
		if (currentContent) void saveArtifact(currentContent);
	};

	onMount(() => {
		let initialized = false;
		const unsubscribeArtifactContents = artifactContents.subscribe((value) => {
			const newContents = (value ?? []).map(entry => {
				const source = sourceContents.find(source => source.id === entry.id);
				return entry === source ? contents.find(local => local.id === entry.id) ?? entry : entry;
			});
			const started = newContents.findLast(entry => entry.live && !sourceContents.some(previous => previous.id === entry.id && previous.live));
			sourceContents = value ?? [];
			contents = newContents;
			const ids = new Set(contents.map(item => item.id));
			tabs = tabs.filter(tab => ids.has(tab.artifactId));
			if (newContents.length === 0) {
				if (initialized) {
					closePanel();
				}
				return;
			}

			if (!initialized) {
				const selectedId = get(artifactSelection);
				openTab(selectedId && ids.has(selectedId) ? selectedId : (started ?? newContents[newContents.length - 1]).id);
				initialized = true;
			} else if (started && !activeKey?.startsWith('code:')) {
				openTab(started.id);
			} else if (activeKey && !tabs.some(tab => tab.key === activeKey)) {
				if (tabs.length) selectTab(tabs.at(-1)!.key);
				else closePanel();
			}
		});
		const unsubscribeArtifactRequest = artifactOpenRequest.subscribe(request => {
			if (request) openTab(request.id, 'preview', request.code);
		});

		return () => {
			pendingRead?.abort();
			if (!get(showArtifacts) || !get(showControls)) openArtifactIds.set(new Set());
			unsubscribeArtifactRequest();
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
			<ArtifactTabs {tabs} active={activeKey} {contents} current={currentContent} panel={artifactPanel}
				bind:addMenuOpen bind:overflowMenuOpen onOpen={openTab} onSelect={selectTab} onClose={closeTab} onMove={moveTab} {saved} {openSaved} />
			<!-- Right side: action buttons + close -->
			<div class="flex shrink-0 items-center gap-1">
				<!-- Download -->
				{#if currentContent}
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
				{/if}

				<!-- Copy (icon only, somente na aba código) -->
				{#if activeTab?.kind === 'code'}
				<CopyButton tippyOptions={panelTooltip} iconClass="size-[18px]" scope={currentContent?.id}
					className="p-2 rounded-lg transition text-gray-500 dark:text-gray-400 hover:bg-gray-200/70 dark:hover:bg-gray-700/70 hover:text-gray-900 dark:hover:text-gray-100"
					write={() => copyToClipboard(getRawCode(currentContent))} />
				{/if}

				<!-- Fullscreen (iframe only, somente na aba preview) -->
				{#if currentContent?.type === 'iframe' && activeTab?.kind === 'preview'}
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
						on:click={closePanel}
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
		{#if (addMenuOpen || overflowMenuOpen) && activeTab?.kind === 'preview'}
			<!-- Pointer events inside the sandboxed iframe do not bubble to the menu. -->
			<button type="button" tabindex="-1" class="absolute inset-0 z-10 cursor-default"
				aria-label={$i18n.t('Dismiss menu')} on:click={closeMenus}></button>
		{/if}
		{#each previews as { tab, artifact } (tab.key)}
			<div class="absolute inset-0" class:invisible={tab.key !== activeKey}
				inert={tab.key !== activeKey} data-active-artifact-preview={tab.key === activeKey ? '' : undefined}>
				{#if artifact.type === 'iframe' || artifact.generatedFile}
					<ArtifactPreview {artifact} on:interact={closeMenus} requestedCode={tab.code ?? null} selected={tab.key === activeKey} manageAudio running={$artifactGenerating} allowForms={$settings?.iframeSandboxAllowForms ?? false} />
				{:else}
					<SvgPanZoom className="w-full h-full max-h-full overflow-hidden" svg={artifact.content} />
				{/if}
			</div>
		{/each}
		{#if activeTab?.kind === 'code' && currentContent}
			{#key currentContent.id}<div class="w-full h-full overflow-hidden" use:initEditor={currentContent}></div>{/key}
		{:else if !contents.length}
			<div class="flex items-center justify-center h-full">
				<div class="flex flex-col items-center gap-2 text-gray-400 dark:text-gray-600">
					<CodeBracket className="size-10 opacity-40" />
					<span class="text-sm font-medium">{$i18n.t('No HTML, CSS, or JavaScript content found.')}</span>
				</div>
			</div>
		{/if}
	</div>
</div>
