<script lang="ts">
	import dayjs from 'dayjs';
	import { toast } from 'svelte-sonner';
	import { tick, getContext, onMount } from 'svelte';

	import { config, settings, temporaryChatEnabled } from '$lib/stores';
	import { user as _user } from '$lib/stores';
	import { copyToClipboard as _copyToClipboard } from '$lib/utils';
	import AttachmentRemoveButton from '$lib/components/common/AttachmentRemoveButton.svelte';
	import { attachmentScroller } from '$lib/utils/attachmentScroll';
	import '../MessageInput/attachmentStrip.css';

	import Name from './Name.svelte';
	import ProfileImage from './ProfileImage.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import FileItem from '$lib/components/common/FileItem.svelte';
	import Markdown from './Markdown.svelte';
	import GitHubRepositoryContent from './GitHubRepositoryContent.svelte';
	import Image from '$lib/components/common/Image.svelte';
	import { userMessageAttachmentUrl, userMessageImageSize } from '$lib/utils/userMessageImageLayout';
	import { imageModeDisplayLabel } from '$lib/utils/imageModes';
	import Model3dViewSlots from '../MessageInput/Model3dViewSlots.svelte';
	import { labelModel3dViews, model3dViewError, savedModel3dFeatures, validModel3dViews } from '$lib/utils/model3dViews';
	import { uploadFile } from '$lib/apis/files';
	import { convertHeicToJpeg } from '$lib/utils';
	import { imageCompressionBounds } from '$lib/utils/imageCompressionBounds';
	import { prepareImageUpload } from '$lib/utils/prepareImageUpload';
	import { messageSnapshotEqual } from '$lib/utils/messageSnapshot';
	import DeleteConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';

	import localizedFormat from 'dayjs/plugin/localizedFormat';

	const i18n = getContext('i18n');
	dayjs.extend(localizedFormat);

	export let user;

	export let chatId;
	export let history;
	export let messageId;

	export let siblings;

	export let gotoMessage: Function;
	export let showPreviousMessage: Function;
	export let showNextMessage: Function;

	export let editMessage: Function;
	export let deleteMessage: Function;

	export let isFirstMessage: boolean;
	export let readOnly: boolean;
	export let editCodeBlock = true;
	export let topPadding = false;

	let showDeleteConfirm = false;

	let messageIndexEdit = false;

	let expanded = false;
	let contentOverflows = false;
	let contentElement: HTMLElement;

	let edit = false;
	let editedContent = '';
	let editedFiles: any[] = [];
	let meshEditBusy = false;
	let meshEditor: Model3dViewSlots;

	let messageEditTextAreaElement: HTMLTextAreaElement;
	let editScrollContainer: HTMLDivElement;

	let message = structuredClone(history.messages[messageId]);
	$: imageModeLabel = imageModeDisplayLabel(message);
	import { artifactRepairPrefix } from '$lib/utils/artifactRepair';
	$: repairPrefix = artifactRepairPrefix(message);
	$: visibleContent = repairPrefix ? message.content.slice(repairPrefix.length) : message.content;
	$: meshFeatures = savedModel3dFeatures(message, (message.childrenIds ?? []).map(id => history.messages[id]));
	$: if (history.messages) {
		const source = history.messages[messageId];
		if (source) {
			if (message.content !== source.content) {
				message = structuredClone(source);
			} else if (!messageSnapshotEqual(message, source)) {
				message = structuredClone(source);
			}
		}
	}

	const copyToClipboard = async (text) => {
		const res = await _copyToClipboard(text);
		if (res) {
			toast.success($i18n.t('Copying to clipboard was successful!'));
		}
	};

	const editMessageHandler = async () => {
		edit = true;
		editedContent = visibleContent ?? '';
		editedFiles = (message.files ?? []).map(file => ({ ...file }));
		if (meshFeatures) editedFiles = labelModel3dViews(editedFiles);

		await tick();

		if (messageEditTextAreaElement) {
			const messagesContainer = document.getElementById('messages-container');
			const savedScrollTop = messagesContainer?.scrollTop;

			messageEditTextAreaElement.style.height = '';
			messageEditTextAreaElement.style.height = `${messageEditTextAreaElement.scrollHeight}px`;

			if (messagesContainer) messagesContainer.scrollTop = savedScrollTop;
			messageEditTextAreaElement?.focus({ preventScroll: true });
		}
	};

	let submittingEdit = false;
	const editMessageConfirmHandler = async (submit = true) => {
		if (meshEditBusy || submittingEdit) return;
		if (meshFeatures && !validModel3dViews(editedFiles)) {
			toast.error($i18n.t(model3dViewError));
			return;
		}
		if (!editedContent && (editedFiles ?? []).length === 0) {
			toast.error($i18n.t('Please enter a message or attach a file.'));
			return;
		}

		submittingEdit = true;
		try {
			if (await editMessage(message.id, { content: repairPrefix + editedContent, files: editedFiles, meshFeatures }, submit) === false) return;
		} finally {
			submittingEdit = false;
		}

		edit = false;
		editedContent = '';
		editedFiles = [];
	};

	async function uploadEditedViews(selected: File[]) {
		const {width, height} = imageCompressionBounds($settings, $config);
		for (const source of selected) {
			if ($config?.file?.max_count != null && editedFiles.length >= $config.file.max_count)
				throw new Error($i18n.t('You can only chat with a maximum of {{maxCount}} file(s) at a time.', {maxCount: $config.file.max_count}));
			if (!source.size) throw new Error($i18n.t('You cannot upload an empty file.'));
			if ($config?.file?.max_size != null && source.size > $config.file.max_size * 1024 * 1024)
				throw new Error($i18n.t('File size should not exceed {{maxSize}} MB.', {maxSize: $config.file.max_size}));
			const converted = source.type === 'image/heic' ? await convertHeicToJpeg(source) : source;
			const blob = Array.isArray(converted) ? converted[0] : converted;
			const file = await prepareImageUpload(blob instanceof File ? blob : new File([blob], source.name, {type: blob.type}), width, height);
			if ($temporaryChatEnabled || chatId?.startsWith('local:')) {
				const url = await new Promise<string>((resolve, reject) => {
					const reader = new FileReader();
					reader.onload = () => resolve(String(reader.result));
					reader.onerror = () => reject(reader.error);
					reader.readAsDataURL(file);
				});
				editedFiles = [...editedFiles, {type: 'image', url}];
			} else {
				const uploaded = await uploadFile(localStorage.token, file, null, false);
				if (!uploaded?.id || uploaded.error) throw new Error(uploaded?.error || $i18n.t('Não foi possível carregar a imagem.'));
				editedFiles = [...editedFiles, {type: 'file', id: uploaded.id, url: uploaded.id, name: file.name,
					content_type: file.type, size: file.size, status: 'uploaded'}];
			}
		}
	}

	const cancelEditMessage = () => {
		edit = false;
		editedContent = '';
		editedFiles = [];
	};

	const deleteMessageHandler = async () => {
		deleteMessage(message.id);
	};

	onMount(() => {
		// console.log('UserMessage mounted');
	});

	function checkOverflow() {
		if (contentElement) {
			// ~5 lines: line-height ~1.5rem * 5 = 7.5rem = 120px
			contentOverflows = contentElement.scrollHeight > 120;
		}
	}

	const isImageAttachment = (file) =>
		file?.type === 'image' || (file?.content_type ?? '').startsWith('image/');

	const getAttachmentUrl = userMessageAttachmentUrl;

	$: if (message.content && contentElement) {
		tick().then(checkOverflow);
	}
</script>

<DeleteConfirmDialog
	animated={false}
	bind:show={showDeleteConfirm}
	title={$i18n.t('Delete message?')}
	on:confirm={() => {
		deleteMessageHandler();
	}}
/>

<div
	class=" flex w-full user-message group"
	dir={$settings.chatDirection}
	id="message-{message.id}"
	style="scroll-margin-top: 3rem;"
>
	{#if !($settings?.chatBubble ?? true)}
		<div class="shrink-0 ltr:mr-5 rtl:ml-5 mt-1 w-8">
		</div>
	{/if}
	<div class="flex-auto w-0 max-w-full pl-1.5">

		<div class="chat-{message.role} w-full min-w-full markdown-prose">
			{#if edit !== true}
				{#if message.files}
					{@const imageFiles = message.files.filter(isImageAttachment)}
					{@const otherFiles = message.files.filter((file) => !isImageAttachment(file))}
					<div
						class="mb-1 w-full flex flex-col justify-end overflow-x-auto gap-1 flex-wrap"
						dir={$settings?.chatDirection ?? 'auto'}
					>
						{#if imageFiles.length > 1}
							{@const gridRemainder = imageFiles.length % 3}
							<div
								class="grid w-full max-w-[26rem] {imageFiles.length === 2
									? 'grid-cols-2'
									: 'grid-cols-3'} gap-1 {($settings?.chatBubble ?? true)
									? 'self-end'
									: ''}"
							>
								{#each imageFiles as file, fileIndex}
									<div
									class="aspect-square min-w-0 overflow-hidden rounded-[0.625rem]"
										style:grid-column-start={imageFiles.length >= 4 &&
										gridRemainder > 0 &&
										fileIndex === imageFiles.length - gridRemainder
											? `${4 - gridRemainder}`
											: undefined}
									>
										<Image
											deferLoading={true}
											src={getAttachmentUrl(file)}
											alt={file?.name ?? ''}
											containerClassName="size-full"
											className="block size-full outline-hidden focus:outline-hidden"
										imageClassName="block size-full rounded-[0.625rem] object-cover"
										/>
									</div>
								{/each}
							</div>
						{:else if imageFiles.length === 1}
							{@const size = userMessageImageSize(imageFiles[0].image_width, imageFiles[0].image_height)}
							<div class="relative max-w-[20rem] shrink-0 {($settings?.chatBubble ?? true) ? 'self-end' : ''}"
								style={size ? `width: min(100%, ${size.width}px); aspect-ratio: ${size.width} / ${size.height};` : undefined}>
								<Image
									src={getAttachmentUrl(imageFiles[0])}
									alt={imageFiles[0]?.name ?? ''}
									containerClassName={size ? 'absolute inset-0 size-full' : 'w-fit max-w-full'}
									className={size ? 'block size-full' : 'w-full'}
									imageClassName={size ? 'm-0! block size-full rounded-[0.625rem] object-contain' : 'max-h-80 max-w-full rounded-[0.625rem] object-contain'}
								/>
							</div>
						{/if}

						{#each otherFiles as file}
							<div class={($settings?.chatBubble ?? true) ? 'self-end' : ''}>
								<FileItem
									item={file}
									chatAttachment={true}
									url={file.url}
									name={file.name}
									type={file.type}
									size={file?.size}
									small={true}
								/>
							</div>
						{/each}
					</div>
				{/if}
			{/if}

			{#if edit === true}
				<div class=" w-full bg-gray-50 dark:bg-gray-800 rounded-[1.25rem] px-5 py-3 mb-2" on:paste={event => {
					const pasted = Array.from(event.clipboardData?.files ?? []).filter(file => file.type.startsWith('image/'));
					if (meshEditor && pasted.length) { event.preventDefault(); event.stopPropagation(); void meshEditor.append(pasted); }
				}}>
					{#if meshFeatures}
						<Model3dViewSlots bind:this={meshEditor} bind:files={editedFiles} bind:busy={meshEditBusy} uploadFiles={uploadEditedViews} />
					{:else if (editedFiles ?? []).length > 0}
						<div data-edit-attachments class="composer-attachment-strip attachment-strip flex min-w-0 max-w-full items-start gap-2 overflow-x-auto overflow-y-hidden mb-1" use:attachmentScroller>
							{#each editedFiles as file, fileIdx (file)}
								{#if isImageAttachment(file)}
									<div class="relative group/attachment shrink-0">
										<Image
											src={getAttachmentUrl(file)}
											alt={file?.name ?? ''}
											attachmentLoading={true}
											imageClassName="composer-image-thumbnail rounded-lg object-cover"
										/>
										<AttachmentRemoveButton label={$i18n.t('Remove file')} on:click={() => {
											editedFiles = editedFiles.filter((_, index) => index !== fileIdx);
										}} />
									</div>
								{:else}
									<FileItem
										item={file}
										chatAttachment={true}
										composerTile={true}
										dismissible={true}
										modal={['file', 'collection'].includes(file.type)}
										name={file.name ?? file.file?.filename ?? ''}
										type={file.type}
										url={file.url}
										size={file.size ?? file.file?.meta?.size}
										loading={file.status === 'uploading'}
										edit={true}
										on:dismiss={() => { editedFiles = editedFiles.filter((_, index) => index !== fileIdx); }}
									/>
								{/if}
							{/each}
						</div>
					{/if}

					<div class="max-h-96 overflow-auto" bind:this={editScrollContainer}>
						<textarea
							id="message-edit-{message.id}"
							bind:this={messageEditTextAreaElement}
							class=" bg-transparent outline-hidden w-full resize-none"
							bind:value={editedContent}
							on:input={(e) => {
								const messagesContainer = document.getElementById('messages-container');
								const savedScrollTop = messagesContainer?.scrollTop;
								const savedInnerScroll = editScrollContainer?.scrollTop;
								const textarea = e.currentTarget as HTMLTextAreaElement;

								textarea.style.height = '';
								textarea.style.height = `${textarea.scrollHeight}px`;

								if (messagesContainer) messagesContainer.scrollTop = savedScrollTop;
								if (editScrollContainer) editScrollContainer.scrollTop = savedInnerScroll;
							}}
							on:keydown={(e) => {
								if (e.key === 'Escape') {
									document.getElementById('close-edit-message-button')?.click();
								}

								const isCmdOrCtrlPressed = e.metaKey || e.ctrlKey;
								const isEnterPressed = e.key === 'Enter';

								if (isCmdOrCtrlPressed && isEnterPressed) {
									document.getElementById('confirm-edit-message-button')?.click();
								}
							}}
						/>
					</div>

					<div class=" mt-2 mb-1 flex justify-end text-sm font-medium">
						<div class="flex space-x-1.5 items-center">
							<button
								id="close-edit-message-button"
								disabled={meshEditBusy}
							class="px-4 py-1.5 text-xs font-medium text-black dark:text-white bg-gray-100 dark:bg-white/10 hover:bg-gray-200 dark:hover:bg-white/5 transition rounded-lg inline-flex items-center"
								on:click={() => {
									cancelEditMessage();
								}}
							>
								{$i18n.t('Cancel')}
							</button>

							<button
								id="confirm-edit-message-button"
								disabled={submittingEdit || meshEditBusy || (!!meshFeatures && !validModel3dViews(editedFiles))}
						class="px-4 py-1.5 text-xs font-medium bg-black text-white dark:bg-white dark:text-black hover:opacity-90 transition rounded-lg inline-flex items-center"
								on:click={() => {
									editMessageConfirmHandler();
								}}
							>
								{$i18n.t('Send')}
							</button>
						</div>
					</div>
				</div>
			{:else if message.content !== ''}
				<div class="w-full">
					<div class="flex {($settings?.chatBubble ?? true) ? 'justify-end pb-1' : 'w-full'}">
						<div
							data-user-message-scroll-anchor={message.files?.length ? '' : undefined}
							class="rounded-xl {($settings?.chatBubble ?? true)
								? `max-w-[80%] px-4 py-2 bg-gray-50 dark:bg-gray-850 ${
										message.files ? 'rounded-tr-lg' : ''
									}`
								: ' w-full'}"
						>
							{#if message.content}
								<div class="relative">
									<div
										bind:this={contentElement}
										class="whitespace-pre-wrap break-words chat-user-content transition-all duration-200"
										style={!expanded && contentOverflows ? 'max-height: 7.5rem; overflow: hidden;' : ''}
									>
										<GitHubRepositoryContent content={imageModeLabel ? $i18n.t(imageModeLabel) : visibleContent} />
									</div>

									{#if !expanded && contentOverflows}
										<div class="absolute bottom-0 left-0 right-0 h-10 bg-gradient-to-t from-gray-50 dark:from-gray-850 to-transparent pointer-events-none"></div>
									{/if}
								</div>

								{#if contentOverflows}
									<button
										class="text-xs text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-200 mt-1 transition"
										on:click={() => { expanded = !expanded; }}
									>
										{expanded ? 'Mostrar menos' : 'Mostrar mais'}
									</button>
								{/if}
							{/if}
						</div>
					</div>
				</div>
			{/if}

			{#if edit !== true}
				<div
					class="flex items-center gap-1 {($settings?.chatBubble ?? true)
						? 'justify-end'
						: ''} text-gray-600 dark:text-gray-500 mt-1"
				>
					{#if !($settings?.chatBubble ?? true)}
						{#if siblings.length > 1}
							<div class="flex self-center" dir="ltr">
								<button
									class="self-center p-1 hover:bg-black/5 dark:hover:bg-white/5 dark:hover:text-white hover:text-black rounded-md transition"
									on:click={() => {
										showPreviousMessage(message);
									}}
								>
									<svg
										xmlns="http://www.w3.org/2000/svg"
										fill="none"
										viewBox="0 0 24 24"
										stroke="currentColor"
										stroke-width="2.5"
										class="size-3.5"
									>
										<path
											stroke-linecap="round"
											stroke-linejoin="round"
											d="M15.75 19.5 8.25 12l7.5-7.5"
										/>
									</svg>
								</button>

								{#if messageIndexEdit}
									<div
										class="text-sm flex justify-center font-semibold self-center dark:text-gray-100 min-w-fit"
									>
										<input
											id="message-index-input-{message.id}"
											type="number"
											value={siblings.indexOf(message.id) + 1}
											min="1"
											max={siblings.length}
											on:focus={(e) => {
												(e.currentTarget as HTMLInputElement).select();
											}}
											on:blur={(e) => {
												gotoMessage(message, Number((e.currentTarget as HTMLInputElement).value) - 1);
												messageIndexEdit = false;
											}}
											on:keydown={(e) => {
												if (e.key === 'Enter') {
													gotoMessage(message, Number((e.currentTarget as HTMLInputElement).value) - 1);
													messageIndexEdit = false;
												}
											}}
											class="bg-transparent font-semibold self-center dark:text-gray-100 min-w-fit outline-hidden"
										/>/{siblings.length}
									</div>
								{:else}
									<!-- svelte-ignore a11y-no-static-element-interactions -->
									<div
										class="text-sm tracking-widest font-semibold self-center dark:text-gray-100 min-w-fit"
										on:dblclick={async () => {
											messageIndexEdit = true;

											await tick();
											const input = document.getElementById(`message-index-input-${message.id}`) as HTMLInputElement | null;
											if (input) {
												input.focus();
												input.select();
											}
										}}
									>
										{siblings.indexOf(message.id) + 1}/{siblings.length}
									</div>
								{/if}

								<button
									class="self-center p-1 hover:bg-black/5 dark:hover:bg-white/5 dark:hover:text-white hover:text-black rounded-md transition"
									on:click={() => {
										showNextMessage(message);
									}}
								>
									<svg
										xmlns="http://www.w3.org/2000/svg"
										fill="none"
										viewBox="0 0 24 24"
										stroke="currentColor"
										stroke-width="2.5"
										class="size-3.5"
									>
										<path
											stroke-linecap="round"
											stroke-linejoin="round"
											d="m8.25 4.5 7.5 7.5-7.5 7.5"
										/>
									</svg>
								</button>
							</div>
						{/if}
					{/if}
					{#if message?.content}
						<Tooltip content={$i18n.t('Copy')} placement="bottom">
							<button
								class="opacity-0 group-hover:opacity-100 p-1 hover:bg-black/5 dark:hover:bg-white/5 rounded-full dark:hover:text-white hover:text-black transition"
								on:click={() => {
									copyToClipboard(visibleContent);
								}}
							>
								<svg
									xmlns="http://www.w3.org/2000/svg"
									fill="none"
									viewBox="0 0 24 24"
									stroke-width="2.3"
									stroke="currentColor"
									class="w-4 h-4"
								>
									<path
										stroke-linecap="round"
										stroke-linejoin="round"
										d="M15.666 3.888A2.25 2.25 0 0013.5 2.25h-3c-1.03 0-1.9.693-2.166 1.638m7.332 0c.055.194.084.4.084.612v0a.75.75 0 01-.75.75H9a.75.75 0 01-.75-.75v0c0-.212.03-.418.084-.612m7.332 0c.646.049 1.288.11 1.927.184 1.1.128 1.907 1.077 1.907 2.185V19.5a2.25 2.25 0 01-2.25 2.25H6.75A2.25 2.25 0 014.5 19.5V6.257c0-1.108.806-2.057 1.907-2.185a48.208 48.208 0 011.927-.184"
									/>
								</svg>
							</button>
						</Tooltip>
					{/if}
					{#if !readOnly}
						<Tooltip content={$i18n.t('Edit')} placement="bottom">
							<button
								class="opacity-0 group-hover:opacity-100 p-1 hover:bg-black/5 dark:hover:bg-white/5 rounded-full dark:hover:text-white hover:text-black transition edit-user-message-button"
								on:click={() => {
									editMessageHandler();
								}}
							>
								<svg
									xmlns="http://www.w3.org/2000/svg"
									fill="none"
									viewBox="0 0 24 24"
									stroke-width="2"
									stroke="currentColor"
									class="w-4 h-4"
								>
									<path
										stroke-linecap="round"
										stroke-linejoin="round"
										d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"
									/>
									<path
										stroke-linecap="round"
										stroke-linejoin="round"
										d="m15 5 4 4"
									/>
								</svg>
							</button>
						</Tooltip>
					{/if}

					{#if $_user?.role === 'admin' || ($_user?.permissions?.chat?.delete_message ?? false)}
						{#if !readOnly && (!isFirstMessage || siblings.length > 1)}
							<Tooltip content={$i18n.t('Delete')} placement="bottom">
								<button
									aria-label={$i18n.t('Delete')}
									class="opacity-0 group-hover:opacity-100 p-1 hover:bg-black/5 dark:hover:bg-white/5 rounded-full dark:hover:text-white hover:text-black transition"
									on:click={() => {
										showDeleteConfirm = true;
									}}
								>
									<svg
										xmlns="http://www.w3.org/2000/svg"
										fill="none"
										viewBox="0 0 24 24"
										stroke-width="2"
										stroke="currentColor"
										class="w-4 h-4"
									>
										<path
											stroke-linecap="round"
											stroke-linejoin="round"
											d="m14.74 9-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 0 1-2.244 2.077H8.084a2.25 2.25 0 0 1-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 0 0-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 0 1 3.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 0 0-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 0 0-7.5 0"
										/>
									</svg>
								</button>
							</Tooltip>
						{/if}
					{/if}

					{#if $settings?.chatBubble ?? true}
						{#if siblings.length > 1}
							<div class="flex self-center" dir="ltr">
								<button
									class="self-center p-1 hover:bg-black/5 dark:hover:bg-white/5 dark:hover:text-white hover:text-black rounded-md transition"
									on:click={() => {
										showPreviousMessage(message);
									}}
								>
									<svg
										xmlns="http://www.w3.org/2000/svg"
										fill="none"
										viewBox="0 0 24 24"
										stroke="currentColor"
										stroke-width="2.5"
										class="size-3.5"
									>
										<path
											stroke-linecap="round"
											stroke-linejoin="round"
											d="M15.75 19.5 8.25 12l7.5-7.5"
										/>
									</svg>
								</button>

								{#if messageIndexEdit}
									<div
										class="text-sm flex justify-center font-semibold self-center dark:text-gray-100 min-w-fit"
									>
										<input
											id="message-index-input-{message.id}"
											type="number"
											value={siblings.indexOf(message.id) + 1}
											min="1"
											max={siblings.length}
											on:focus={(e) => {
												(e.currentTarget as HTMLInputElement).select();
											}}
											on:blur={(e) => {
												gotoMessage(message, Number((e.currentTarget as HTMLInputElement).value) - 1);
												messageIndexEdit = false;
											}}
											on:keydown={(e) => {
												if (e.key === 'Enter') {
													gotoMessage(message, Number((e.currentTarget as HTMLInputElement).value) - 1);
													messageIndexEdit = false;
												}
											}}
											class="bg-transparent font-semibold self-center dark:text-gray-100 min-w-fit outline-hidden"
										/>/{siblings.length}
									</div>
								{:else}
									<!-- svelte-ignore a11y-no-static-element-interactions -->
									<div
										class="text-sm tracking-widest font-semibold self-center dark:text-gray-100 min-w-fit"
										on:dblclick={async () => {
											messageIndexEdit = true;

											await tick();
											const input = document.getElementById(`message-index-input-${message.id}`) as HTMLInputElement | null;
											if (input) {
												input.focus();
												input.select();
											}
										}}
									>
										{siblings.indexOf(message.id) + 1}/{siblings.length}
									</div>
								{/if}

								<button
									class="self-center p-1 hover:bg-black/5 dark:hover:bg-white/5 dark:hover:text-white hover:text-black rounded-md transition"
									on:click={() => {
										showNextMessage(message);
									}}
								>
									<svg
										xmlns="http://www.w3.org/2000/svg"
										fill="none"
										viewBox="0 0 24 24"
										stroke="currentColor"
										stroke-width="2.5"
										class="size-3.5"
									>
										<path
											stroke-linecap="round"
											stroke-linejoin="round"
											d="m8.25 4.5 7.5 7.5-7.5 7.5"
										/>
									</svg>
								</button>
							</div>
						{/if}
					{/if}
				</div>
			{/if}
		</div>
	</div>
</div>
