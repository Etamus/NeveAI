<script lang="ts">
	import { slowTooltipDelay } from '$lib/utils/tooltipTiming';
	import type { WorkBook } from 'xlsx';
	import DOMPurify from 'dompurify';

	import { getContext, onMount, onDestroy, tick } from 'svelte';
	import { fetchEditFile, readableEditFile } from '$lib/utils/artifactEditRequest';

	import { formatFileSize } from '$lib/utils';
	import { truncateFileName } from '$lib/utils/fileViewer';
	import { NEVEAI_API_BASE_URL } from '$lib/constants';
	import { getKnowledgeById } from '$lib/apis/knowledge';
	import { getFileById, getFileContentById } from '$lib/apis/files';

	import CodeBlock from '$lib/components/chat/Messages/CodeBlock.svelte';
	import Markdown from '$lib/components/chat/Messages/Markdown.svelte';

	const i18n = getContext('i18n');

	import Modal from './Modal.svelte';
	import MobileModalTitle from './MobileModalTitle.svelte';
	import XMark from '../icons/XMark.svelte';
	import Switch from './Switch.svelte';
	import Tooltip from './Tooltip.svelte';
	import dayjs from 'dayjs';
	import Spinner from './Spinner.svelte';
	import OrbitingSpheres from './OrbitingSpheres.svelte';
	import PDFViewer from './PDFViewer.svelte';
	import SheetTabs from './SheetTabs.svelte';
	import BinarySpreadsheetPreview from './BinarySpreadsheetPreview.svelte';
	import { isBinarySpreadsheet } from '$lib/utils/binarySpreadsheet';
	import GeneratedMusicPlayer from '$lib/components/chat/Messages/GeneratedMusicPlayer.svelte';
	import GeneratedVideoPlayer from '$lib/components/chat/Messages/GeneratedVideoPlayer.svelte';

	import ZoomSurface from './ZoomSurface.svelte';
	import PresentationSlide from '$lib/components/common/PresentationSlide.svelte';

	export let item;
	export let show = false;
	export let edit = false;
	export let animated = true;
	export let chatAttachment = false;

	let enableFullContent = false;
	let loading = false;

	let isPDF = false;
	let isAudio = false;
	let isVideo = false;
	let isImage = false;
	let isExcel = false;
	let isDocx = false;
	let isPptx = false;
	let isPlainText = false;
	let videoPreviewReady = false;
	let textRead: AbortController | undefined;
	let previewText = '';
	let textError = false;
	let revisedText: Promise<string> | undefined;
	$: revised = item?.generated && item?.source === 'artifact-edit';
	onDestroy(() => textRead?.abort());

	let excelWorkbook: WorkBook | null = null;
	let excelSheetNames: string[] = [];
	let selectedSheet = '';
	let excelHtml = '';
	const excelSheetCache = new Map<object, Promise<string>>();
	let excelRenderRevision = 0;
	let excelError = '';

	// DOCX state
	let docxHtml = '';
	let docxError = '';

	// PPTX state
	$: slideCount = presentation?.count ?? 0;
	let pptxCurrentSlide = 0;
	let pptxError = '';

	let presentation: Awaited<ReturnType<typeof import('$lib/utils/pptxToHtml').pptxToImages>> | null = null;

	$: isMesh = item?.meta?.data?.source === 'neve-model3d';
	$: isPDF =
		item?.meta?.content_type === 'application/pdf' ||
		(item?.name && item?.name.toLowerCase().endsWith('.pdf'));

	$: isMarkdown =
		item?.meta?.content_type === 'text/markdown' ||
		(item?.name && item?.name.toLowerCase().endsWith('.md'));

	$: isPlainText =
		item?.pastedText === true || mediaContentType.startsWith('text/') ||
		mediaContentType.startsWith('application/x-subrip') ||
		mediaContentType === 'application/rtf' ||
		/\.(?:txt|srt|vtt|rtf|log)$/.test(mediaFileName);

	$: isCode =
		item?.name &&
		(item.name.toLowerCase().endsWith('.py') ||
			item.name.toLowerCase().endsWith('.js') ||
			item.name.toLowerCase().endsWith('.ts') ||
			item.name.toLowerCase().endsWith('.java') ||
			item.name.toLowerCase().endsWith('.html') ||
			item.name.toLowerCase().endsWith('.css') ||
			item.name.toLowerCase().endsWith('.json') ||
			item.name.toLowerCase().endsWith('.cpp') ||
			item.name.toLowerCase().endsWith('.c') ||
			item.name.toLowerCase().endsWith('.h') ||
			item.name.toLowerCase().endsWith('.sh') ||
			item.name.toLowerCase().endsWith('.bash') ||
			item.name.toLowerCase().endsWith('.yaml') ||
			item.name.toLowerCase().endsWith('.yml') ||
			item.name.toLowerCase().endsWith('.xml') ||
			item.name.toLowerCase().endsWith('.sql') ||
			item.name.toLowerCase().endsWith('.go') ||
			item.name.toLowerCase().endsWith('.rs') ||
			item.name.toLowerCase().endsWith('.php') ||
			item.name.toLowerCase().endsWith('.rb'));

	$: mediaContentType = (
		item?.meta?.content_type ??
		item?.content_type ??
		item?.file?.meta?.content_type ??
		''
	).toLowerCase();
	$: mediaFileName = (item?.name ?? item?.filename ?? item?.file?.filename ?? '').toLowerCase();
	$: binarySheet = item?.type === 'file' && isBinarySpreadsheet(mediaFileName, mediaContentType);

	$: isVideo =
		mediaContentType.startsWith('video/') ||
		['.mp4', '.mov', '.mkv', '.avi', '.m4v', '.webm'].some((extension) =>
			mediaFileName.endsWith(extension)
		);

	$: isAudio =
		mediaContentType.startsWith('audio/') ||
		(item?.name && item?.name.toLowerCase().endsWith('.mp3')) ||
		(item?.name && item?.name.toLowerCase().endsWith('.wav')) ||
		(item?.name && item?.name.toLowerCase().endsWith('.ogg')) ||
		(item?.name && item?.name.toLowerCase().endsWith('.m4a')) ||
		(item?.name && item?.name.toLowerCase().endsWith('.flac')) ||
		(item?.name && item?.name.toLowerCase().endsWith('.aac')) ||
		(item?.name && item?.name.toLowerCase().endsWith('.opus'));

	$: isImage =
		(item?.meta?.content_type ?? '').startsWith('image/') ||
		(item?.name &&
			(item.name.toLowerCase().endsWith('.png') ||
				item.name.toLowerCase().endsWith('.jpg') ||
				item.name.toLowerCase().endsWith('.jpeg') ||
				item.name.toLowerCase().endsWith('.gif') ||
				item.name.toLowerCase().endsWith('.webp') ||
				item.name.toLowerCase().endsWith('.svg') ||
				item.name.toLowerCase().endsWith('.bmp') ||
				item.name.toLowerCase().endsWith('.ico')));

	$: isExcel =
		item?.meta?.content_type === 'application/vnd.ms-excel' ||
		item?.meta?.content_type ===
			'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' ||
		item?.meta?.content_type === 'text/csv' ||
		item?.meta?.content_type === 'application/csv' ||
		(item?.name &&
			(item.name.toLowerCase().endsWith('.xls') ||
				item.name.toLowerCase().endsWith('.xlsx') ||
				item.name.toLowerCase().endsWith('.csv')));

	$: isDocx =
		item?.meta?.content_type ===
			'application/vnd.openxmlformats-officedocument.wordprocessingml.document' ||
		(item?.name && item.name.toLowerCase().endsWith('.docx'));

	$: isPptx =
		item?.meta?.content_type ===
			'application/vnd.openxmlformats-officedocument.presentationml.presentation' ||
		(item?.name && item.name.toLowerCase().endsWith('.pptx'));

	const loadExcelContent = async () => {
		try {
			excelError = '';
			const [arrayBuffer, { read }] = await Promise.all([
				getFileContentById(item.id),
				import('xlsx')
			]);
			excelWorkbook = read(arrayBuffer, { type: 'array' });
			excelSheetCache.clear();
			excelSheetNames = excelWorkbook.SheetNames;

			if (excelSheetNames.length > 0) {
				selectedSheet = excelSheetNames[0];
				await renderExcelSheet();
			}
		} catch (error) {
			console.error('Error loading Excel/CSV file:', error);
			excelError = $i18n.t('Failed to load Excel/CSV file. Please try downloading it instead.');
		}
	};

	const renderExcelSheet = async () => {
		if (!excelWorkbook || !selectedSheet) return;
		const worksheet = excelWorkbook.Sheets[selectedSheet];
		const revision = ++excelRenderRevision;
		let rendered = excelSheetCache.get(worksheet);
		if (!rendered) {
			rendered = import('$lib/utils/excelToTable').then(({ excelToTable }) => excelToTable(worksheet)).then(result => {
				// Share in-flight work, but do not retain very large rendered sheets.
				if (result.html.length > 2_000_000) excelSheetCache.delete(worksheet);
				return result.html;
			});
			excelSheetCache.set(worksheet, rendered);
			if (excelSheetCache.size > 2) excelSheetCache.delete(excelSheetCache.keys().next().value!);
		}
		try {
			const html = await rendered;
			if (revision === excelRenderRevision) excelHtml = html;
		} catch (error) {
			excelSheetCache.delete(worksheet);
			throw error;
		}
	};

	$: if (selectedSheet && excelWorkbook) {
		renderExcelSheet();
	}

	const loadDocxContent = async () => {
		try {
			docxError = '';
			const [arrayBuffer, mammoth] = await Promise.all([
				getFileContentById(item.id),
				import('mammoth')
			]);
			const result = await mammoth.convertToHtml({ arrayBuffer });
			docxHtml = DOMPurify.sanitize(result.value);
		} catch (error) {
			console.error('Error loading DOCX file:', error);
			docxError = $i18n.t('Failed to load DOCX file. Please try downloading it instead.');
		}
	};

	let slideRevision = 0;
	const loadPptxContent = async () => {
		const revision = ++slideRevision;
		try {
			pptxError = '';
			const [arrayBuffer, { pptxToImages }] = await Promise.all([
				getFileContentById(item.id),
				import('$lib/utils/pptxToHtml')
			]);
			if (!show || revision !== slideRevision) return;
			const result = await pptxToImages(arrayBuffer);
			if (!show || revision !== slideRevision) return;
			presentation = result;
			pptxCurrentSlide = 0;
		} catch (error) {
			if (!show || revision !== slideRevision) return;
			console.error('Error loading PPTX file:', error);
			pptxError = $i18n.t('Failed to load PPTX file. Please try downloading it instead.');
		}
	};

	const loadContent = async () => {
		textRead?.abort();
		const read = textRead = new AbortController();
		previewText = '';
		textError = false;
		if (revised) {
			revisedText = readableEditFile(item.name, item.content_type, item.size)
				? fetchEditFile(item.id, item.name, read.signal) : undefined;
			return;
		}
		if (isMesh) { loading = false; return; }
		if (item?.type === 'collection') {
			loading = true;

			const knowledge = await getKnowledgeById(localStorage.token, item.id).catch((e) => {
				console.error('Error fetching knowledge base:', e);
				return null;
			});

			if (knowledge) {
				item.files = knowledge.files || [];
			}
			loading = false;
		} else if (item?.type === 'file') {
			loading = true;
			const attachment = item;
			const inlineText = attachment.file?.data?.content;
			const file = await getFileById(localStorage.token, item.id).catch((e) => {
				console.error('Error fetching file:', e);
				return null;
			});
			if (read.signal.aborted) return;
			if (file) {
				item.file = file || {};
			}
			await tick();
			if (read.signal.aborted) return;
			previewText = [file?.data?.content, inlineText, attachment?.content]
				.find((value) => typeof value === 'string' && value.trim()) ?? '';
			if (!previewText && (isMarkdown || isCode || isPlainText) && !isExcel && !isImage) {
				try {
					const buffer = await getFileContentById(attachment.id, read.signal);
					if (!buffer) throw new Error('Missing file content');
					if (!read.signal.aborted) previewText = new TextDecoder('utf-8').decode(buffer);
				} catch {
					if (!read.signal.aborted) textError = true;
				}
			}
			if (read.signal.aborted) return;

			// Load Excel content if it's an Excel file
			if (isExcel && !binarySheet) {
				await loadExcelContent();
			}
			if (isDocx) {
				await loadDocxContent();
			}
			if (isPptx && show) {
				await loadPptxContent();
			}

			if (!read.signal.aborted) loading = false;
		}

		await tick();
	};

function clearPresentation() {
	textRead?.abort();
	slideRevision++;
	presentation = null;
	pptxCurrentSlide = 0;
}

$: if (show) {
	videoPreviewReady = false;
	loadContent();
} else clearPresentation();

$: if (show) {
	enableFullContent = item?.context === 'full';
}

	onMount(() => {
		if (item?.context === 'full') {
			enableFullContent = true;
		}

	});
</script>

<Modal
	bind:show
	{animated}
	size="md"
	className="file-preview-window"
>
	<div class="file-viewer-content font-primary w-full h-[min(30rem,calc(100dvh-2rem))] min-h-0 flex flex-col">
		<div class="shrink-0">
			<div class="file-preview-header">
				<div class="file-preview-title">
					<MobileModalTitle>
						<span data-file-preview-name class="line-clamp-1 cursor-default">
							{truncateFileName(item?.name ?? 'File')}
						</span>
						{#if item?.size}
							<span class="file-viewer-size mt-0.5 block text-xs font-normal leading-tight text-gray-500">{formatFileSize(item.size)}</span>
						{/if}
					</MobileModalTitle>
				</div>
				{#if edit}
					<Tooltip tippyOptions={{ delay: [slowTooltipDelay, 0] }} content={enableFullContent
						? $i18n.t('Extract the entire content.')
						: $i18n.t('Default to segmented retrieval for focused and relevant content extraction, this is recommended for most cases.')}>
						<div data-file-retrieval class="flex shrink-0 items-center gap-1.5 text-xs">
							{$i18n.t(enableFullContent ? 'Using Entire Document' : 'Using Focused Retrieval')}
							<Switch bind:state={enableFullContent} on:change={(e) => {
								item._contextManuallySet = true;
								delete item._fileGenerationDefaultContext;
								item.context = e.detail ? 'full' : undefined;
							}} />
						</div>
					</Tooltip>
				{/if}
				<button data-mobile-modal-close type="button" aria-label={$i18n.t('Close')} on:click={() => show = false}>
					<XMark className="size-4" />
				</button>
			</div>

			{#if item?.type === 'collection' || item?.knowledge}
			<div class="px-3">
				<div class="file-viewer-metadata flex flex-col items-center md:flex-row gap-1 justify-between w-full">
					<div class="flex flex-wrap gap-x-2 gap-y-1 text-xs text-gray-500">
						{#if item?.type === 'collection'}
							{#if item?.type}
								<div class="capitalize shrink-0">{item.type}</div>
							{/if}

							{#if item?.description}
								<div class="line-clamp-1">{item.description}</div>
							{/if}

							{#if item?.created_at}
								<div class="capitalize shrink-0">
									{dayjs(item.created_at * 1000).format('LL')}
								</div>
							{/if}
						{/if}

						{#if item?.knowledge}
							<div class="capitalize shrink-0">
								{$i18n.t('Knowledge Base')}
							</div>
						{/if}
					</div>
				</div>
			</div>
			{/if}
		</div>

		<div class="flex-1 min-h-0 flex flex-col overflow-hidden px-3 pb-3 pt-2">
			{#if !loading || isMesh || isPDF || isPptx || isImage}
				<div
					class="file-preview-surface flex-1 {isPDF || isVideo || isImage || binarySheet || isExcel || isPptx
						? 'overflow-hidden'
						: 'overflow-auto'}"
				>
					{#if item?.type === 'collection'}
						<div>
							{#each item?.files as file}
								<div class="flex items-center gap-2 mb-2">
									<div class="flex-shrink-0 text-xs">
										{file?.meta?.name}
									</div>
								</div>
							{/each}
						</div>
					{/if}

					{#if revised}
						{#if revisedText}
							{#await revisedText}<OrbitingSpheres className="size-5" />
							{:then text}<pre data-generated-text-preview class="h-full overflow-auto whitespace-pre-wrap break-words p-3 text-sm">{text}</pre>
							{:catch}<p role="alert">{$i18n.t('This file could not be read as bounded UTF-8 text.')}</p>{/await}
						{:else}<p role="alert">{$i18n.t('This file could not be read as bounded UTF-8 text.')}</p>{/if}
					{:else if isMesh}
						{#await import('./MeshResult.svelte') then mesh}<svelte:component this={mesh.default} id={item.id} name={item.name} deferred={false} previewOnly />{/await}
					{:else if isImage}
						<div class="file-image-viewport relative h-full w-full overflow-hidden">
							<ZoomSurface src={`${NEVEAI_API_BASE_URL}/files/${item.id}/content`} alt={item?.name ?? 'Image'} imageClass="file-image-target rounded-lg" />
						</div>
					{:else if isAudio}
						<div
							class="flex h-full min-h-0 w-full flex-col gap-4 px-1 {chatAttachment &&
							item?.file?.data?.content
								? ''
								: 'justify-center'}"
						>
							<GeneratedMusicPlayer src={`${NEVEAI_API_BASE_URL}/files/${item.id}/content`} fileId={item.id} name={item.name} />
							{#if chatAttachment && item?.file?.data?.content}
								<div class="min-h-0 w-full flex-1 overflow-y-auto text-sm leading-relaxed">
									<Markdown content={item.file.data.content} id="audio-transcription-preview" />
								</div>
							{/if}
						</div>
					{:else if isVideo}
						<div class="relative flex h-full w-full items-center justify-center overflow-hidden">
							<GeneratedVideoPlayer src={`${NEVEAI_API_BASE_URL}/files/${item.id}/content`} fileId={item.id} name={item.name} fitContainer revealAfterMetadata on:ready={()=>videoPreviewReady=true} />
							{#if !videoPreviewReady}<div class="pointer-events-none absolute inset-0 grid place-items-center"><svelte:component this={chatAttachment || edit || item?.generated ? OrbitingSpheres : Spinner} className="size-5" /></div>{/if}
						</div>
					{:else if textError}
						<p role="alert" class="p-3 text-sm text-gray-500">{$i18n.t('Could not read file.')}</p>
					{:else}
						{#if isPDF}
							<div class="h-full w-full overflow-hidden rounded-lg">
								<PDFViewer
									url={`${NEVEAI_API_BASE_URL}/files/${item.id}/content`}
									className="w-full h-full border-0"
								/>
							</div>
							{:else if binarySheet}
								{#key item.id}<BinarySpreadsheetPreview id={item.id} />{/key}
							{:else if isExcel}
							{#if excelError}
								<div class="text-red-500 text-sm p-4">
									{excelError}
								</div>
							{:else}
								<div class="flex h-full min-h-0 min-w-0 flex-col gap-2.5">
								{#if excelSheetNames.length > 1}
									<SheetTabs sheets={excelSheetNames} selected={selectedSheet} onSelect={(sheet) => selectedSheet = sheet} />
								{/if}

								{#if excelHtml}
									<div class="office-preview min-h-0 flex-1 overflow-auto">
										{@html excelHtml}
									</div>
								{:else}
									<div class="text-gray-500 text-sm p-4">Sem conteúdo</div>
								{/if}
								</div>
							{/if}
						{:else if isCode}
							<div class="text-sm relative">
								<CodeBlock
									code={previewText}
									lang={item.name.split('.').pop()}
									token={null}
									edit={false}
									run={false}
									save={false}
								/>
							</div>
						{:else if isMarkdown}
							<div class="text-sm prose dark:prose-invert max-w-full p-3">
								<Markdown content={previewText} id="markdown-viewer" />
							</div>
						{:else if isDocx}
							{#if docxError}
								<div class="text-red-500 text-sm p-4">{docxError}</div>
							{:else if docxHtml}
								<div class="office-preview p-4 prose dark:prose-invert max-w-full text-sm">
									{@html docxHtml}
								</div>
							{:else}
								<div class="text-gray-500 text-sm p-4">Sem conteúdo</div>
							{/if}
						{:else if isPptx}
							{#if pptxError}
								<div class="text-red-500 text-sm p-4">{pptxError}</div>
							{:else if loading || slideCount > 0}
								<div class="presentation-preview flex h-full min-h-0 flex-col">
									<div class="min-h-0 flex-1 overflow-hidden">
										{#key pptxCurrentSlide}
											<PresentationSlide {presentation} index={pptxCurrentSlide} />
										{/key}
									</div>
									{#if slideCount > 1}
										<div class="slide-navigation flex shrink-0 items-center justify-center gap-3 py-2 text-sm text-gray-500">
											<button
												class="p-1.5 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-30"
												disabled={pptxCurrentSlide === 0}
												on:click={() => (pptxCurrentSlide = Math.max(0, pptxCurrentSlide - 1))}
											>
												<svg
													xmlns="http://www.w3.org/2000/svg"
													viewBox="0 0 20 20"
													fill="currentColor"
													class="size-5"
												>
													<path
														fill-rule="evenodd"
														d="M11.78 5.22a.75.75 0 0 1 0 1.06L8.06 10l3.72 3.72a.75.75 0 1 1-1.06 1.06l-4.25-4.25a.75.75 0 0 1 0-1.06l4.25-4.25a.75.75 0 0 1 1.06 0Z"
														clip-rule="evenodd"
													/>
												</svg>
											</button>
											<span>{pptxCurrentSlide + 1} / {slideCount}</span>
											<button
												class="p-1.5 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-800 disabled:opacity-30"
												disabled={pptxCurrentSlide === slideCount - 1}
												on:click={() =>
													(pptxCurrentSlide = Math.min(
														slideCount - 1,
														pptxCurrentSlide + 1
													))}
											>
												<svg
													xmlns="http://www.w3.org/2000/svg"
													viewBox="0 0 20 20"
													fill="currentColor"
													class="size-5"
												>
													<path
														fill-rule="evenodd"
														d="M8.22 5.22a.75.75 0 0 1 1.06 0l4.25 4.25a.75.75 0 0 1 0 1.06l-4.25 4.25a.75.75 0 0 1-1.06-1.06L11.94 10 8.22 6.28a.75.75 0 0 1 0-1.06Z"
														clip-rule="evenodd"
													/>
												</svg>
											</button>
										</div>
									{/if}
								</div>
							{:else}
								<div class="text-gray-500 text-sm p-4">Sem conteúdo</div>
							{/if}
						{:else}
							<div class="text-xs whitespace-pre-wrap p-3">
								{previewText || item?.file?.data?.content || 'Sem conteúdo'}
							</div>
						{/if}
					{/if}
				</div>
			{:else}
				<div class="flex flex-1 min-h-0 items-center justify-center">
					<svelte:component this={chatAttachment || edit || item?.generated ? OrbitingSpheres : Spinner} className="size-5" />
				</div>
			{/if}
		</div>
	</div>
</Modal>

<style>
	@media (max-width: 767px) {
		.file-viewer-metadata { align-items: flex-start; padding-left: 44px; }
	}
	@media (max-width: 767px) {
		.file-viewer-content button[aria-label] { min-height: 36px; }
		.file-viewer-content button[aria-label]:has(> :global(svg)) { min-width: 36px; }
	}
	.file-image-viewport {
		contain: paint;
		isolation: isolate;
	}

	:global(.excel-table-container table) {
		width: 100%;
		border-collapse: collapse;
		font-size: 0.875rem;
		line-height: 1.25rem;
	}

	:global(.excel-table-container table td),
	:global(.excel-table-container table th) {
		border-width: 1px;
		border-style: solid;
		border-color: var(--color-gray-300, #cdcdcd);
		padding: 0.5rem 0.75rem;
		text-align: left;
	}

	:global(.dark .excel-table-container table td),
	:global(.dark .excel-table-container table th) {
		border-color: var(--color-gray-600, #676767);
	}

	:global(.excel-table-container table th) {
		background-color: var(--color-gray-100, #ececec);
		font-weight: 600;
	}

	:global(.dark .excel-table-container table th) {
		background-color: var(--color-gray-800, #333);
		color: var(--color-gray-100, #ececec);
	}

	:global(.excel-table-container table tr:nth-child(even)) {
		background-color: var(--color-gray-50, #f9f9f9);
	}

	:global(.dark .excel-table-container table tr:nth-child(even)) {
		background-color: rgba(38, 38, 38, 0.5);
	}

	:global(.excel-table-container table tr:hover) {
		background-color: var(--color-gray-100, #ececec);
	}

	:global(.dark .excel-table-container table tr:hover) {
		background-color: rgba(51, 51, 51, 0.5);
	}
</style>
