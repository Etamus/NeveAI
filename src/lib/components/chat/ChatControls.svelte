<script context="module" lang="ts">
	let savedTab: 'files' = 'files';
</script>

<script lang="ts">
	import { Pane, PaneResizer, type PaneAPI } from 'paneforge';
	import { v4 as uuidv4 } from 'uuid';

	import { onMount, tick, getContext } from 'svelte';
	import { artifactContents, showControls, showCallOverlay, showArtifacts, showEmbeds, showFileNavPath, selectedTerminalId } from '$lib/stores';
	import { artifactOwnerId, ownsGeneratedPreview, type ArtifactResult } from '$lib/utils/artifactResults';
	import { requestArtifactEdit, type ArtifactEditTarget } from '$lib/utils/artifactEditRequest';

	import { uploadFile } from '$lib/apis/files';
	import { toast } from 'svelte-sonner';

	import CallOverlay from './MessageInput/CallOverlay.svelte';
	import Drawer from '../common/Drawer.svelte';
	import Artifacts from './Artifacts.svelte';
	import Embeds from './ChatControls/Embeds.svelte';
	import FileNav from './FileNav.svelte';
	const i18n = getContext('i18n');

	export let history;
	export let models = [];

	export let chatId = null;

	export let chatFiles = [];
	export let params = {};

	export let eventTarget: EventTarget;
	export let submitPrompt: Function;
	export let artifactRepairReady = false;
	export let stopResponse: Function;
	export let showMessage: Function;
	export let files;
	export let modelId;

	export let pane: PaneAPI | null = null;

	let largeScreen = false;
	let dragged = false;
	let minSize = 0;
	let paneReady = false;
	const CONTROLS_MIN_WIDTH_PX = 350;
	const CHAT_MIN_WIDTH_WITH_ARTIFACTS_PX = 520;
	const CHAT_MIN_PERCENT_WITH_ARTIFACTS = 38;

	// Tab state for Controls+Files panel
	let activeTab = savedTab;
	// svelte-ignore reactive_declaration_module_script_dependency
	$: {
		savedTab = activeTab;
	}

	$: hasMessages = history?.messages && Object.keys(history.messages).length > 0;

	$: tip = history?.messages?.[history.currentId];
	$: canSendRepair = artifactRepairReady && chatId && tip?.role === 'assistant' && tip.done !== false;
	const sendArtifactRepair = (source: ArtifactResult, diagnostic: string, target: ArtifactEditTarget) => {
		const owner = history?.messages?.[artifactOwnerId(source)];
		if (
			!canSendRepair || owner?.role !== 'assistant' || owner.done === false ||
			(source.generatedFile ? !ownsGeneratedPreview(owner, source) : source.id !== `${owner.id}:html`) ||
			!$artifactContents?.some(item => item.id === source.id)
		) return;

		if (target.message_id === owner.id) requestArtifactEdit(diagnostic, target, source.id);
	};

	const getPaneBounds = (containerWidth: number) => {
		const min = Math.floor((CONTROLS_MIN_WIDTH_PX / containerWidth) * 100);
		const artifactMax = Math.min(
			100 - CHAT_MIN_PERCENT_WITH_ARTIFACTS,
			100 - Math.ceil((CHAT_MIN_WIDTH_WITH_ARTIFACTS_PX / containerWidth) * 100)
		);
		const max = $showArtifacts ? Math.max(min, artifactMax) : 100;

		return { min, max };
	};

	const getCurrentPaneBounds = () => {
		const container = document.getElementById('chat-container') as HTMLElement | null;
		if (!container) return { min: minSize, max: 100 };

		return getPaneBounds(container.clientWidth);
	};

	const clampPaneSize = (persist = false) => {
		if (!largeScreen || !$showControls || !pane || !pane.isExpanded()) return;

		const { min, max } = getCurrentPaneBounds();
		const size = pane.getSize();
		const nextSize = Math.min(Math.max(size, min), max);
		if (nextSize !== size) {
			pane.resize(nextSize);
		}

		if (persist) {
			const container = document.getElementById('chat-container');
			if (container) {
				localStorage.chatControlsSize = Math.floor((nextSize / 100) * container.clientWidth);
			}
		}
	};

	const requestPaneClamp = async () => {
		await tick();
		clampPaneSize(true);
	};

	$: showFilesTab = !!$selectedTerminalId;

	// Auto-close if nothing to show
	$: if (!showFilesTab && !$showArtifacts && !$showEmbeds && !$showCallOverlay) {
		showControls.set(false);
	}

	$: if (largeScreen && $showControls && pane) {
		$showArtifacts;
		$showEmbeds;
		$showCallOverlay;
		showFilesTab;
		requestPaneClamp();
	}

	// Auto-switch to Files tab when display_file is triggered
	$: if ($showFileNavPath) {
		activeTab = 'files';
		showControls.set(true);
	}

	// Auto-open Files tab when a terminal is selected
	$: if ($selectedTerminalId) {
		activeTab = 'files';
		showControls.set(true);
	}

	// Attach a terminal file to the chat input
	const handleTerminalAttach = async (blob: Blob, name: string, contentType: string) => {
		const tempItemId = uuidv4();
		const fileItem = {
			type: 'file',
			file: '',
			id: null,
			url: '',
			name,
			collection_name: '',
			status: 'uploading',
			error: '',
			itemId: tempItemId,
			size: blob.size
		};

		files = [...files, fileItem];

		try {
			const file = new File([blob], name, { type: contentType || 'application/octet-stream' });
			const uploaded = await uploadFile(localStorage.token, file);
			if (!uploaded) throw new Error('Upload failed');

			const idx = files.findIndex((f) => f.itemId === tempItemId);
			if (idx !== -1) {
				files[idx] = {
					...fileItem,
					status: 'uploaded',
					file: uploaded,
					id: uploaded.id,
					url: `${uploaded.id}`,
					collection_name: uploaded?.meta?.collection_name
				};
				files = files;
			}
			toast.success($i18n.t('File attached to chat'));
		} catch (e) {
			files = files.filter((f) => f.itemId !== tempItemId);
			toast.error($i18n.t('Failed to attach file'));
		}
	};

	export const openPane = () => {
		// Always open at 50% of the chat container width
		const { min, max } = getCurrentPaneBounds();
		const target = Math.min(Math.max(50, min), max);
		pane.resize(target);
		clampPaneSize(true);
	};

	const handleMediaQuery = async (e) => {
		if (e.matches) {
			largeScreen = true;
			if ($showCallOverlay) {
				showCallOverlay.set(false);
				await tick();
				showCallOverlay.set(true);
			}
		} else {
			largeScreen = false;
			if ($showCallOverlay) {
				showCallOverlay.set(false);
				await tick();
				showCallOverlay.set(true);
			}
			pane = null;
		}
	};

	const onMouseDown = () => {
		dragged = true;
	};
	const onMouseUp = () => {
		dragged = false;
	};

	onMount(() => {
		const mediaQuery = window.matchMedia('(min-width: 1024px)');
		mediaQuery.addEventListener('change', handleMediaQuery);
		handleMediaQuery(mediaQuery);

		let resizeObserver: ResizeObserver | null = null;
		let isDestroyed = false;

		// Wait for Svelte to render the Pane after largeScreen changed
		const init = async () => {
			await tick();

			if (isDestroyed) return;

			// If controls were persisted as open, set the pane to the saved size
			if ($showControls && pane) {
				openPane();
			}

			setTimeout(() => {
				paneReady = true;
			}, 0);

			const container = document.getElementById('chat-container') as HTMLElement;
			if (!container) return;

			minSize = getPaneBounds(container.clientWidth).min;
			resizeObserver = new ResizeObserver((entries) => {
				for (let entry of entries) {
					const width = entry.contentRect.width;
					const { min, max } = getPaneBounds(width);
					minSize = min;
					if ($showControls) {
						if (pane && pane.isExpanded() && pane.getSize() < min) {
							pane.resize(min);
						} else if (pane && pane.isExpanded() && pane.getSize() > max) {
							pane.resize(max);
						} else {
							let size = Math.floor(
								(parseInt(localStorage?.chatControlsSize) / container.clientWidth) * 100
							);
							if (size < min && pane) pane.resize(min);
							if (size > max && pane) pane.resize(max);
						}
					}
				}
			});
			resizeObserver.observe(container);
		};
		init();

		document.addEventListener('mousedown', onMouseDown);
		document.addEventListener('mouseup', onMouseUp);

		return () => {
			isDestroyed = true;
			paneReady = false;
			resizeObserver?.disconnect();
			if (!largeScreen) {
				showControls.set(false);
			}
			mediaQuery.removeEventListener('change', handleMediaQuery);
			document.removeEventListener('mousedown', onMouseDown);
			document.removeEventListener('mouseup', onMouseUp);
		};
	});

	const closeHandler = () => {
		if (!largeScreen) {
			showControls.set(false);
		}
		showArtifacts.set(false);
		showEmbeds.set(false);
		if ($showCallOverlay) showCallOverlay.set(false);
	};

	$: if (paneReady && !chatId) closeHandler();
</script>

{#if !largeScreen}
	{#if $showControls}
		<Drawer
			show={$showControls}
			animated={!$showArtifacts}
			onClose={() => showControls.set(false)}
			className="min-h-[100dvh] !bg-white dark:!bg-gray-850 border-l border-gray-200/80 dark:border-gray-700/60"
		>
			<div class="h-[100dvh] flex flex-col">
				{#if $showCallOverlay}
					<div
						class="h-full max-h-[100dvh] bg-white text-gray-700 dark:bg-black dark:text-gray-300 flex justify-center"
					>
						<CallOverlay
							bind:files
							{submitPrompt}
							{stopResponse}
							{modelId}
							{chatId}
							{eventTarget}
							on:close={() => showControls.set(false)}
						/>
					</div>
				{:else if $showEmbeds}
					<Embeds />
				{:else if $showArtifacts}
					{#key chatId}<Artifacts sendRepair={sendArtifactRepair} repairEnabled={!!canSendRepair} />{/key}
				{:else if showFilesTab}
					<!-- Files panel -->
					<div class="flex flex-col h-full min-h-0">
						<div class="flex items-center justify-between px-2 pt-2.5 pb-2 shrink-0">
							<span class="px-2.5 py-1 text-sm font-medium text-gray-900 dark:text-white">
								{$i18n.t('Files')}
							</span>
							<button data-window-close
								class="p-1 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-800 transition text-gray-500 dark:text-gray-400"
								on:click={() => showControls.set(false)}
								aria-label={$i18n.t('Close')}
							>
								<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" class="size-4">
									<path stroke-linecap="round" stroke-linejoin="round" d="M6 18 18 6M6 6l12 12" />
								</svg>
							</button>
						</div>
						<div class="flex-1 min-h-0">
							{#if $selectedTerminalId}
								<FileNav onAttach={handleTerminalAttach} />
							{/if}
						</div>
					</div>
				{/if}
			</div>
		</Drawer>
	{/if}
{:else}
	{#if $showControls}
		<PaneResizer
			class="relative flex items-center justify-center group border-l border-gray-50 dark:border-gray-850/30 hover:border-gray-200 dark:hover:border-gray-800 transition z-20"
			id="controls-resizer"
		>
			<div
				class="absolute -left-1.5 -right-1.5 -top-0 -bottom-0 z-20 cursor-col-resize bg-transparent"
			/>
		</PaneResizer>
	{/if}

	<Pane
		bind:pane
		defaultSize={0}
		class="z-10 bg-white dark:bg-gray-850 border-l border-gray-200/70 dark:border-gray-700/50 shadow-[-4px_0_16px_0_rgba(0,0,0,0.04)] dark:shadow-[-4px_0_16px_0_rgba(0,0,0,0.20)]"
		onResize={(size) => {
			if ($showControls && pane.isExpanded()) {
				const { min, max } = getCurrentPaneBounds();

				if (size < min) {
					pane.resize(min);
					localStorage.chatControlsSize = 0;
					return;
				}

				if (size > max) {
					pane.resize(max);
					const container = document.getElementById('chat-container');
					if (container) {
						localStorage.chatControlsSize = Math.floor((max / 100) * container.clientWidth);
					}
					return;
				} else {
					const container = document.getElementById('chat-container');
					localStorage.chatControlsSize = Math.floor((size / 100) * container.clientWidth);
				}
			}
		}}
		onCollapse={() => {
			if (paneReady) showControls.set(false);
		}}
		collapsible={true}
	>
		{#if $showControls}
			<div class="flex max-h-full min-h-full">
				<div
					class="w-full {($showArtifacts || $showEmbeds)
						? ' '
						: 'bg-white dark:shadow-lg dark:bg-gray-850'} z-40 pointer-events-auto scrollbar-hidden"
					id="controls-container"
				>
					{#if $showCallOverlay}
						<div class="w-full h-full flex justify-center">
							<CallOverlay
								bind:files
								{submitPrompt}
								{stopResponse}
								{modelId}
								{chatId}
								{eventTarget}
								on:close={() => showControls.set(false)}
							/>
						</div>
					{:else if $showEmbeds}
						<Embeds overlay={dragged} />
					{:else if $showArtifacts}
						{#key chatId}<Artifacts overlay={dragged} sendRepair={sendArtifactRepair} repairEnabled={!!canSendRepair} />{/key}
					{:else if showFilesTab}
						<!-- Files panel -->
						<div class="flex flex-col h-full min-h-0">
							<div class="flex items-center justify-between px-2 pt-2.5 pb-2 shrink-0">
								<span class="px-2.5 py-1 text-sm font-medium text-gray-900 dark:text-white">
									{$i18n.t('Files')}
								</span>
								<button data-window-close
									class="p-1 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-800 transition text-gray-500 dark:text-gray-400"
									on:click={() => showControls.set(false)}
									aria-label={$i18n.t('Close')}
								>
									<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" class="size-4">
										<path stroke-linecap="round" stroke-linejoin="round" d="M6 18 18 6M6 6l12 12" />
									</svg>
								</button>
							</div>
							<div class="flex-1 min-h-0">
								{#if $selectedTerminalId}
									<FileNav onAttach={handleTerminalAttach} overlay={dragged} />
								{/if}
							</div>
						</div>
					{/if}
				</div>
			</div>
		{/if}
	</Pane>
{/if}
