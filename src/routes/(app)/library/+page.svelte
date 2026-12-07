<script context="module" lang="ts">
	let lastWindow: { owner: string; artifacts: LibraryFile[]; files: LibraryFile[]; hasMore: boolean } | undefined;
</script>

<script lang="ts">
	import { getContext, onMount, onDestroy } from 'svelte';
	import { getGeneratedFiles } from '$lib/apis/files';
	import { formatFileSize } from '$lib/utils';
	import { NEVEAI_API_BASE_URL } from '$lib/constants';
	import FileItemModal from '$lib/components/common/FileItemModal.svelte';
	import MeshResult from '$lib/components/common/MeshResult.svelte';
	import Modal from '$lib/components/common/Modal.svelte';
	import LibraryPoster from '$lib/components/common/LibraryPoster.svelte';
	import ArtifactPreview from '$lib/components/chat/ArtifactPreview.svelte';
	import SvgPanZoom from '$lib/components/common/SVGPanZoom.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { observeArtifactPanel } from '$lib/utils/artifacts/activity';
	import { libraryArtifacts, libraryKind, resolveLibraryArtifact, type LibraryFile } from '$lib/utils/libraryArtifacts';
	import type { I18nStore } from '$lib/i18n';
	import XMark from '$lib/components/icons/XMark.svelte';
	import Document from '$lib/components/icons/Document.svelte';
	import Cube from '$lib/components/icons/Cube.svelte';
	import CodeBracket from '$lib/components/icons/CodeBracket.svelte';
	import MusicNote from '$lib/components/icons/MusicNote.svelte';
	import DocumentThumbnail from '$lib/components/common/DocumentThumbnail.svelte';
	import Sidebar from '$lib/components/icons/Sidebar.svelte';
	import Search from '$lib/components/icons/Search.svelte';
	import { chatId, mobile, selectedFolder, settings, showSidebar, user } from '$lib/stores';
	const i18n = getContext<I18nStore>('i18n');
	const tabs = [
		{ id: 'all', label: 'All' },
		{ id: 'image', label: 'Images' },
		{ id: 'video', label: 'Videos' },
		{ id: 'audio', label: 'Songs' },
		{ id: 'document', label: 'Documents' },
		{ id: 'artifact', label: 'Artifacts' },
		{ id: 'mesh', label: 'Models' }
	];
	let kind = 'all';
	let query = '';
	$: searchQuery = query.trim();
	// The router can paint the new page before onMount starts either revalidation.
	const initialWindow = lastWindow?.owner === $user?.id ? lastWindow : undefined;
	let files: LibraryFile[] = initialWindow?.files ?? [];
	let artifacts: LibraryFile[] = initialWindow?.artifacts ?? [];
	let artifactLimit = 50;
	let indexController: AbortController | undefined;
	let indexLoading = false;
	let indexQueued = false;
	let indexError = '';
	let indexUpdated = 0;
	let viewerController: AbortController | undefined;
	let artifactResult: ReturnType<typeof resolveLibraryArtifact>;
	let iframeElement: HTMLIFrameElement;
	let loading = true;
	let settledEmpty = false;
	let hasMore = initialWindow?.hasMore ?? false;
	let error = '';
	let selectedFile: any = null;
	let showViewer = false;
	let timer: ReturnType<typeof setTimeout>;
	let requestId = 0;
	let loadController: AbortController | undefined;
	let refreshQueued = false;
	let mounted = false;
	let refreshedAt = 0;
	const url = (file: any) => `${NEVEAI_API_BASE_URL}/files/${file.id}/content`;
	const thumbnailUrl = (file: any) =>
		`${NEVEAI_API_BASE_URL}/files/${file.id}/thumbnail?v=${file.updated_at ?? file.created_at ?? ''}`;
	const loadPreview = (
		node: HTMLImageElement | HTMLVideoElement,
		options: { src: string; fallback?: string; eager?: boolean }
	) => {
		let source = options.src;
		let fallback = options.fallback;
		let loaded = false;
		let disposed = false;
		let revision = 0;
		let replacement: HTMLImageElement | undefined;
		let observer: IntersectionObserver | undefined;
		const image = node instanceof HTMLImageElement ? node : undefined;
		const reveal = async () => {
			if (!image || !image.naturalWidth) return;
			const currentRevision = revision;
			const currentSource = image.src;
			try { await image.decode(); } catch {
				if (!image.complete || !image.naturalWidth) return;
			}
			if (!disposed && revision === currentRevision && image.src === currentSource) {
				image.dataset.previewReady = 'true';
			}
		};
		const useFallback = () => {
			if (!image) return;
			delete image.dataset.previewReady;
			if (fallback) {
				const original = new URL(fallback, window.location.href).href;
				if (image.src !== original) image.src = original;
			}
		};
		const cancelReplacement = () => {
			if (!replacement) return;
			replacement.onload = replacement.onerror = null;
			replacement.src = '';
			replacement = undefined;
		};
		const load = () => {
			const currentRevision = ++revision;
			cancelReplacement();
			if (image?.dataset.previewReady === 'true') {
				// Keep the decoded preview visible while a newer file version is fetched.
				const pending = new Image();
				replacement = pending;
				pending.decoding = 'async';
				pending.onload = async () => {
					try { await pending.decode(); } catch {
						if (!pending.complete || !pending.naturalWidth) return;
					}
					if (!disposed && revision === currentRevision) {
						image.src = pending.src;
						replacement = undefined;
					}
				};
				pending.onerror = () => {
					if (!disposed && revision === currentRevision && fallback) {
						const original = new URL(fallback, window.location.href).href;
						if (pending.src !== original) pending.src = original;
					}
				};
				pending.src = source;
			} else node.src = source;
			loaded = true;
			observer?.disconnect();
		};
		image?.addEventListener('load', reveal);
		image?.addEventListener('error', useFallback);
		// Prefetch nearby rows without requesting several screens of full media at once.
		if (options.eager || typeof IntersectionObserver === 'undefined') load();
		else {
			observer = new IntersectionObserver(
				(entries) => { if (entries.some((entry) => entry.isIntersecting)) load(); },
				{ root: node.closest('main'), rootMargin: '480px' }
			);
			observer.observe(node);
		}
		return {
			update(next: { src: string; fallback?: string; eager?: boolean }) {
				fallback = next.fallback;
				if (next.src !== source) {
					source = next.src;
					if (loaded) load();
				}
				if (next.eager && !loaded) load();
			},
			destroy() {
				disposed = true;
				revision++;
				observer?.disconnect();
				cancelReplacement();
				image?.removeEventListener('load', reveal);
				image?.removeEventListener('error', useFallback);
			}
		};
	};
	$: wantsArtifacts = kind === 'all' || kind === 'artifact';
	$: matchingArtifacts = wantsArtifacts ? artifacts.filter(file => file.filename.toLocaleLowerCase().includes(searchQuery.toLocaleLowerCase())) : [];
	$: visibleFiles = [...files.filter(file => (kind === 'all' || libraryKind(file) === kind) &&
		(file.filename ?? '').toLocaleLowerCase().includes(searchQuery.toLocaleLowerCase())), ...matchingArtifacts.slice(0, artifactLimit)]
		.sort((a, b) => (b.created_at ?? 0) - (a.created_at ?? 0));
	async function loadIndex(userId: string, changed = false) {
		if (!userId) return;
		if (indexLoading) { if (changed) indexQueued = true; return; }
		const controller = indexController = new AbortController();
		indexLoading = true;
		indexError = '';
		try {
			const rows = await libraryArtifacts(userId, controller.signal);
			if (!controller.signal.aborted) {
				artifacts = rows;
				if (lastWindow?.owner === userId) lastWindow.artifacts = rows.slice(0, 250);
				indexUpdated = Date.now();
			}
		} catch (cause) {
			if (!controller.signal.aborted) indexError = String(cause);
		} finally {
			if (!controller.signal.aborted) {
				indexLoading = false;
				if (indexQueued) { indexQueued = false; void loadIndex(userId); }
			}
		}
	}
	function selectIndex(userId: string) {
		indexController?.abort();
		indexLoading = false;
		indexQueued = false;
		indexError = '';
		if (!lastWindow || lastWindow.owner !== userId) lastWindow = { owner: userId, artifacts: [], files: [], hasMore: false };
		artifacts = lastWindow.artifacts;
		files = lastWindow.files;
		hasMore = lastWindow.hasMore;
		settledEmpty = false;
		void loadIndex(userId);
	}
	$: ownerId = $user?.id ?? '';
	$: if (mounted) selectIndex(ownerId);
	const load = async (more = false, preservePages = false) => {
		const id = ++requestId;
		loadController?.abort();
		const controller = new AbortController();
		loadController = controller;
		const requestedKind = kind;
		const requestedQuery = searchQuery;
		const requestedOwner = ownerId;
		let windowSize = preservePages ? Math.max(50, Math.ceil(files.length / 50) * 50) : 50;
		const start = more ? files.length : 0;
		loading = true;
		error = '';
		try {
			if (requestedKind === 'artifact') {
				files = [];
				hasMore = false;
				refreshedAt = Date.now();
				return;
			}
			const results: any[] = [];
			let lastPage: any[] = [];
			let pageSize = 50;
			for (let offset = 0; offset < windowSize; offset += pageSize) {
				pageSize = Math.min(1000, windowSize - offset);
				lastPage = await getGeneratedFiles(
					localStorage.token, requestedKind === 'mesh' ? 'document' : requestedKind, requestedQuery, start + offset, controller.signal, pageSize
				);
				if (id !== requestId) return;
				results.push(...lastPage);
				if (lastPage.length < pageSize) break;
				// The legacy API groups GLBs and documents. Skip full pages of the other kind.
				if (offset + pageSize === windowSize && (requestedKind === 'mesh' || requestedKind === 'document') &&
					!results.some(file => libraryKind(file) === requestedKind)) windowSize += 100;
			}
			// Commit the refreshed window together so later pages never disappear between requests.
			const nextFiles = [
				...new Map((more ? [...files, ...results] : results).map((file) => [file.id, file])).values()
			];
			if (JSON.stringify(nextFiles) !== JSON.stringify(files)) files = nextFiles;
			refreshedAt = Date.now();
			settledEmpty = files.length === 0;
			hasMore = lastPage.length === pageSize;
			if (requestedKind === 'all' && !requestedQuery && lastWindow?.owner === requestedOwner) {
				lastWindow.files = nextFiles.slice(0, 50);
				lastWindow.hasMore = nextFiles.length > 50 || hasMore;
			}
		} catch (cause) {
			if (id === requestId && !controller.signal.aborted) error = String(cause);
		} finally {
			if (id === requestId) {
				loading = false;
				if (refreshQueued) {
					refreshQueued = false;
					void load(false, true);
				}
			}
		}
	};
	const restartListing = () => {
		artifactLimit = 50;
		requestId++;
		loadController?.abort();
		loading = true;
		clearTimeout(timer);
		timer = setTimeout(() => load(), searchQuery ? 180 : 0);
	};
	$: if (mounted) {
		kind;
		ownerId;
		searchQuery;
		restartListing();
	}
	const open = (file: any) => {
		viewerController?.abort();
		if (file.artifactSource) {
			viewerController = new AbortController();
			artifactResult = resolveLibraryArtifact(file, viewerController.signal, $user?.id ?? '');
		}
		selectedFile = {
			id: file.id,
			name: file.filename,
			type: 'file',
			meta: file.meta,
			viewKind: libraryKind(file),
			size: file.meta?.size
		};
		showViewer = true;
	};
	$: if (!showViewer) viewerController?.abort();
	const refreshFiles = () => {
		if (!document.hidden && !showViewer && !loading && Date.now() - refreshedAt > 1000) void load(false, true);
	};
	const refreshOnReturn = () => {
		refreshFiles();
		if (!document.hidden && !showViewer && Date.now() - indexUpdated > 1000) void loadIndex(ownerId);
	};
	onMount(() => {
		chatId.set('');
		selectedFolder.set(null);
		mounted = true;
		window.addEventListener('focus', refreshOnReturn);
		const filesChanged = () => {
			void loadIndex(ownerId, true);
			if (loading) refreshQueued = true;
			else void load(false, true);
		};
		window.addEventListener('neve:files-changed', filesChanged);
		document.addEventListener('visibilitychange', refreshOnReturn);
		const poll = setInterval(refreshFiles, 15000);
		return () => {
			clearInterval(poll);
			window.removeEventListener('focus', refreshOnReturn);
			window.removeEventListener('neve:files-changed', filesChanged);
			document.removeEventListener('visibilitychange', refreshOnReturn);
		};
	});
	onDestroy(() => {
		clearTimeout(timer);
		requestId++;
		loadController?.abort();
		indexController?.abort();
		viewerController?.abort();
	});
</script>

<div class="library-page h-full flex flex-col bg-white dark:bg-black text-gray-900 dark:text-gray-100">
	<header class="flex items-center gap-3 px-5 py-4 shrink-0">
		<div class="flex min-w-0 items-center gap-2">
		{#if $mobile}
			<button type="button" class="grid size-9 place-items-center rounded-lg hover:bg-gray-100 dark:hover:bg-gray-800" aria-label={$i18n.t('Open Sidebar')} on:click={() => showSidebar.set(true)}><Sidebar className="size-5" /></button>
		{/if}
		<h1 class="text-xl font-semibold whitespace-nowrap shrink-0">{$i18n.t('Library')}</h1>
		</div>
	</header>
	<div class="library-toolbar flex flex-wrap items-center justify-between gap-3 px-5 pb-4 shrink-0">
	<nav class="flex min-w-0 max-w-full gap-1 overflow-x-auto" aria-label={$i18n.t('Library')}>
		{#each tabs as tab}<button
				class="px-3 py-1.5 rounded-lg text-sm font-medium whitespace-nowrap {kind === tab.id
					? 'bg-gray-100 dark:bg-gray-800'
					: 'text-gray-500 hover:bg-gray-100 dark:hover:bg-gray-900'}"
				aria-pressed={kind === tab.id}
				on:click={() => {
					if (kind !== tab.id) {
						requestId++;
						loadController?.abort();
						loading = true;
						kind = tab.id;
					}
				}}>{$i18n.t(tab.label)}</button
			>{/each}
	</nav>
		<div class="library-search search-field search-surface ml-auto shrink-0 flex items-center px-2.5">
			<div class="flex min-w-0 flex-1 items-center">
				<div class="self-center ml-1 mr-3"><Search className="size-3.5" /></div>
				<input aria-label={$i18n.t('Search library')} placeholder={$i18n.t('Search library')} bind:value={query}
					class="min-w-0 w-full text-sm py-1.5 rounded-r-xl outline-hidden bg-transparent" />
			</div>
		</div>
	</div>
	<main class="flex-1 min-h-0 overflow-y-auto px-5 pb-6" aria-busy={loading || (wantsArtifacts && indexLoading)}>
		{#if wantsArtifacts && indexError}<div role="alert" class="py-3 text-sm text-gray-500">{$i18n.t('Artifacts')}: {indexError}
			<button class="underline" on:click={() => loadIndex($user?.id ?? '')}>{$i18n.t('Retry')}</button>
		</div>{/if}
		{#if error}<div role="alert" class="py-8 text-sm text-gray-500">
				{error} <button class="underline" on:click={() => load(false, true)}>{$i18n.t('Retry')}</button>
			</div>{/if}
		{#if visibleFiles.length === 0 && !error && !(wantsArtifacts && (indexError || indexLoading)) && (!loading || settledEmpty)}<p
				class="py-12 text-center text-sm text-gray-500"
			>
				{$i18n.t(searchQuery ? 'No matching creations' : 'No creations yet')}
			</p>{/if}
		<div class="library-grid">
			{#each visibleFiles as file, fileIndex (file.id)}
				<article class="overflow-hidden rounded-2xl">
					<button
						class="library-item block w-full text-left relative overflow-hidden rounded-2xl aspect-[4/3] bg-gray-100 dark:bg-gray-850"
						on:click={() => open(file)}
						aria-label={file.filename}
					>
						<div class="h-full w-full overflow-hidden flex items-center justify-center">
							{#if libraryKind(file) === 'image'}<img
									use:loadPreview={{ src: thumbnailUrl(file), fallback: url(file), eager: fileIndex < 12 }}
									alt=""
									loading="eager"
									fetchpriority={fileIndex < 8 ? 'high' : 'auto'}
									decoding="async"
									class="library-preview size-full object-cover"
								/>
							{:else if libraryKind(file) === 'video'}<video
									use:loadPreview={{ src: url(file), eager: fileIndex < 12 }}
									preload="metadata"
									muted
									playsinline
									class="size-full object-cover"><track kind="captions" /></video
								>
							{:else if libraryKind(file) === 'audio'}<MusicNote className="size-12 text-gray-500" />
							{:else}<div class="h-full w-full flex flex-col min-w-0">
									<div
										class="flex items-center gap-2 px-3 py-2.5 border-b border-gray-200/70 dark:border-gray-700/50 shrink-0"
									>
										<svelte:component this={file.artifactSource ? CodeBracket : libraryKind(file) === 'mesh' ? Cube : Document} className="size-4 shrink-0 text-gray-500" /><span
											class="truncate text-xs font-medium"
											title={file.filename}>{file.filename}</span
										>
									</div>
									<div class="relative flex-1 min-h-0 overflow-hidden">
										{#if file.artifactSource || libraryKind(file) === 'mesh'}
											{#key JSON.stringify([$user?.id, file.updated_at ?? file.created_at])}
												<LibraryPoster {file} userId={$user?.id ?? ''} />
											{/key}
										{:else}<DocumentThumbnail {file} />{/if}
									</div>
								</div>{/if}
						</div>
					</button>
				</article>
			{/each}
		</div>
		{#if hasMore || matchingArtifacts.length > artifactLimit}<div class="flex justify-center pt-5">
				<button
					class="text-sm px-4 py-2 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-800"
					disabled={loading}
					on:click={() => { artifactLimit += 50; if (hasMore) void load(true); }}>{$i18n.t('Load more')}</button
				>
			</div>{/if}
	</main>
</div>
{#if showViewer}
	{#if selectedFile?.viewKind === 'mesh' || selectedFile?.viewKind === 'artifact'}
		<Modal bind:show={showViewer} size={selectedFile.viewKind === 'mesh' ? 'md' : 'xl'}>
			<div class="file-preview-window">
				<div class="file-preview-header">
					<div class="file-preview-title">
						<div data-file-preview-name class="truncate">{selectedFile.name}</div>
						{#if selectedFile.size}
							<div class="file-viewer-size mt-0.5 text-xs font-normal leading-tight text-gray-500">{formatFileSize(selectedFile.size)}</div>
						{/if}
					</div>
					<button data-window-close type="button" aria-label={$i18n.t('Close')} on:click={() => showViewer = false}><XMark className="size-4" /></button>
				</div>
				{#if selectedFile.viewKind === 'mesh'}
					<MeshResult id={selectedFile.id} name={selectedFile.name} deferred={false} previewOnly />
				{:else}
					<div class="h-[min(70dvh,48rem)]" use:observeArtifactPanel>
						{#await artifactResult}
							<div role="status" class="grid h-full place-items-center"><Spinner /></div>
						{:then artifact}
							{#if artifact.type === 'svg'}
								<SvgPanZoom className="size-full overflow-hidden" svg={artifact.content} />
							{:else}
								<ArtifactPreview {artifact} bind:iframeElement allowForms={$settings?.iframeSandboxAllowForms ?? false} />
							{/if}
						{:catch cause}
							<p role="alert" class="p-4 text-sm">{String(cause)}</p>
						{/await}
					</div>
				{/if}
			</div>
		</Modal>
	{:else}
		<FileItemModal item={selectedFile} bind:show={showViewer} />
	{/if}
{/if}

<style>
	@media (max-width: 767px) {
		header { padding-inline: 0.875rem; }
		.library-toolbar { padding-inline: 0.875rem; }
		nav { flex-wrap: wrap; }
		nav button { padding-inline: 0.5rem; font-size: 0.75rem; min-height: 36px; }
		main { padding-inline: 0.875rem; padding-bottom: max(1rem, env(safe-area-inset-bottom, 0px)); }
		main .library-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
	}
	.library-grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(min(100%, 210px), 1fr));
		gap: 16px;
	}
	.library-grid > article {
		aspect-ratio: 4 / 3;
	}
	.library-preview {
		visibility: hidden;
	}
	.library-preview:global([data-preview-ready='true']) {
		visibility: visible;
	}
	.library-item::after {
		content: '';
		position: absolute;
		inset: 0;
		border-radius: inherit;
		pointer-events: none;
		background: rgb(0 0 0 / 12%);
		box-shadow: inset 0 0 0 2px rgb(128 128 128 / 35%);
		opacity: 0;
		transition: opacity 140ms ease;
	}
	.library-item:hover::after {
		opacity: 1;
	}
	.library-item:focus-visible {
		outline: 2px solid #888;
		outline-offset: 3px;
	}
</style>
