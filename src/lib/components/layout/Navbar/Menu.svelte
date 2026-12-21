<script lang="ts">
	import { Check } from '@lucide/svelte';
	import { DropdownMenu } from 'bits-ui';
	import { getContext, tick } from 'svelte';

	import { downloadChatFile } from '$lib/utils/chatFileSave';
	import { copyToClipboard, createMessagesList } from '$lib/utils';
	import { useCopyFeedback } from '$lib/utils/copyFeedback';

	import { temporaryChatEnabled, user, settings, folders } from '$lib/stores';
	import { fade } from 'svelte/transition';
	import { getChatById } from '$lib/apis/chats';

	import Dropdown from '$lib/components/common/Dropdown.svelte';
	import Clipboard from '$lib/components/icons/Clipboard.svelte';
	import AdjustmentsHorizontal from '$lib/components/icons/AdjustmentsHorizontal.svelte';
	import Cube from '$lib/components/icons/Cube.svelte';
	import Folder from '$lib/components/icons/Folder.svelte';
	import Share from '$lib/components/icons/Share.svelte';
	import Messages from '$lib/components/chat/Messages.svelte';

	const i18n = getContext('i18n');
	const { copied, run: copyConversation } = useCopyFeedback();


	export let moveChatHandler: Function;


	export let chat;
	export let onClose: Function = () => {};
	export let show = false;

	let showFullMessages = false;
	let downloadOpen = false;
	let downloadTrigger: HTMLElement;
	let downloadPanel: HTMLElement;
	let moveOpen = false;
	let moveTrigger: HTMLElement;
	let movePanel: HTMLElement;

	function pointerInSubmenu(event: PointerEvent, triggerEl?: HTMLElement, panelEl?: HTMLElement) {
		if (!triggerEl || !panelEl) return true;
		const {clientX:x, clientY:y} = event;
		const trigger = triggerEl.getBoundingClientRect();
		const panel = panelEl.getBoundingClientRect();
		const contains = (r: DOMRect) => x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
		const inGap = x >= Math.min(trigger.right, panel.right) && x <= Math.max(trigger.left, panel.left)
			&& y >= Math.max(trigger.top, panel.top) && y <= Math.min(trigger.bottom, panel.bottom);
		return contains(trigger) || contains(panel) || inGap;
	}

	function trackSubmenus(event: PointerEvent) {
		if (event.pointerType === 'touch') return;
		if (downloadOpen && !pointerInSubmenu(event, downloadTrigger, downloadPanel)) downloadOpen = false;
		if (moveOpen && !pointerInSubmenu(event, moveTrigger, movePanel)) moveOpen = false;
	}

	const getChatAsText = async () => {
		const history = chat.chat.history;
		const messages = createMessagesList(history, history.currentId);
		const chatText = messages.reduce((a, message, i, arr) => {
			return `${a}### ${message.role.toUpperCase()}\n${message.content}\n\n`;
		}, '');

		return chatText.trim();
	};

	const downloadTxt = () => downloadChatFile(`chat-${chat.chat.title}.txt`, async () => new Blob([await getChatAsText()], {type:'text/plain'}));

	const downloadPdf = () => downloadChatFile(`chat-${chat.chat.title}.pdf`, async () => {
		const [{ default: jsPDF }, { default: html2canvas }] = await Promise.all([
			import('jspdf'),
			import('html2canvas-pro')
		]);

		if ($settings?.stylizedPdfExport ?? true) {
			showFullMessages = true;
			await tick();

			const containerElement = document.getElementById('full-messages-container');
			if (containerElement) {
				try {
					const isDarkMode = document.documentElement.classList.contains('dark');
					const virtualWidth = 800; // px, fixed width for cloned element

					// Clone and style
					const clonedElement = containerElement.cloneNode(true) as HTMLElement;
					clonedElement.classList.add('text-black');
					clonedElement.classList.add('dark:text-white');
					clonedElement.style.width = `${virtualWidth}px`;
					clonedElement.style.position = 'absolute';
					clonedElement.style.left = '-9999px';
					clonedElement.style.height = 'auto';
					document.body.appendChild(clonedElement);

					// Wait for DOM update/layout
					await new Promise((r) => setTimeout(r, 100));

					// Render entire content once
					const canvas = await html2canvas(clonedElement, {
						backgroundColor: isDarkMode ? '#000' : '#fff',
						useCORS: true,
						scale: 2, // increase resolution
						width: virtualWidth
					});

					document.body.removeChild(clonedElement);

					const pdf = new jsPDF('p', 'mm', 'a4');
					const pageWidthMM = 210;
					const pageHeightMM = 297;

					// Convert page height in mm to px on canvas scale for cropping
					// Get canvas DPI scale:
					const pxPerMM = canvas.width / virtualWidth; // width in px / width in px?
					// Since 1 page width is 210 mm, but canvas width is 800 px at scale 2
					// Assume 1 mm = px / (pageWidthMM scaled)
					// Actually better: Calculate scale factor from px/mm:
					// virtualWidth px corresponds directly to 210mm in PDF, so pxPerMM:
					const pxPerPDFMM = canvas.width / pageWidthMM; // canvas px per PDF mm

					// Height in px for one page slice:
					const pagePixelHeight = Math.floor(pxPerPDFMM * pageHeightMM);

					let offsetY = 0;
					let page = 0;

					while (offsetY < canvas.height) {
						// Height of slice
						const sliceHeight = Math.min(pagePixelHeight, canvas.height - offsetY);

						// Create temp canvas for slice
						const pageCanvas = document.createElement('canvas');
						pageCanvas.width = canvas.width;
						pageCanvas.height = sliceHeight;

						const ctx = pageCanvas.getContext('2d');

						// Draw the slice of original canvas onto pageCanvas
						ctx.drawImage(
							canvas,
							0,
							offsetY,
							canvas.width,
							sliceHeight,
							0,
							0,
							canvas.width,
							sliceHeight
						);

						const imgData = pageCanvas.toDataURL('image/jpeg', 0.7);

						// Calculate image height in PDF units keeping aspect ratio
						const imgHeightMM = (sliceHeight * pageWidthMM) / canvas.width;

						if (page > 0) pdf.addPage();

						if (isDarkMode) {
							pdf.setFillColor(0, 0, 0);
							pdf.rect(0, 0, pageWidthMM, pageHeightMM, 'F'); // black bg
						}

						pdf.addImage(imgData, 'JPEG', 0, 0, pageWidthMM, imgHeightMM);

						offsetY += sliceHeight;
						page++;
					}

					return pdf.output('blob');
				} catch (error) {
					throw error;
				} finally {
					showFullMessages = false;
				}
			}
		} else {
			console.log('Downloading PDF');

			const chatText = await getChatAsText();

			const doc = new jsPDF();

			// Margins
			const left = 15;
			const top = 20;
			const right = 15;
			const bottom = 20;

			const pageWidth = doc.internal.pageSize.getWidth();
			const pageHeight = doc.internal.pageSize.getHeight();
			const usableWidth = pageWidth - left - right;

			// Font size and line height
			const fontSize = 8;
			doc.setFontSize(fontSize);
			const lineHeight = fontSize * 1; // adjust if needed

			// Split the markdown into lines (handles \n)
			const paragraphs = chatText.split('\n');

			let y = top;

			for (let paragraph of paragraphs) {
				// Wrap each paragraph to fit the width
				const lines = doc.splitTextToSize(paragraph, usableWidth);

				for (let line of lines) {
					// If the line would overflow the bottom, add a new page
					if (y + lineHeight > pageHeight - bottom) {
						doc.addPage();
						y = top;
					}
					doc.text(line, left, y);
					y += lineHeight * 0.5;
				}
				// Add empty line at paragraph breaks
				y += lineHeight * 0.1;
			}

			return doc.output('blob');
		}
		throw new Error('PDF unavailable');
	});

	const downloadJSONExport = async () => {
		if (chat.id) await downloadChatFile(`chat-export-${Date.now()}.json`, async () => {
			let chatObj = null;

			if ((chat?.id ?? '').startsWith('local') || $temporaryChatEnabled) {
				chatObj = chat;
			} else {
				chatObj = await getChatById(localStorage.token, chat.id);
			}

			let blob = new Blob([JSON.stringify([chatObj])], {
				type: 'application/json'
			});
			return blob;
		});
	};
</script>

<svelte:window on:pointermove={trackSubmenus} />

{#if showFullMessages}
	<div class="hidden w-full h-full flex-col">
		<div id="full-messages-container">
			<Messages
				className="h-full flex pt-4 pb-8 w-full"
				chatId={`chat-preview-${chat?.id ?? ''}`}
				user={$user}
				readOnly={true}
				history={chat.chat.history}
				autoScroll={true}
				sendMessage={() => {}}
				continueResponse={() => {}}
				regenerateResponse={() => {}}
				messagesCount={null}
				editCodeBlock={false}
			/>
		</div>
	</div>
{/if}

<Dropdown
	bind:show
	on:change={(e) => {
		if (e.detail === false) {
			onClose();
		}
	}}
>
	<slot />

	<div slot="content">
		<DropdownMenu.Content
			data-neve-chat-more-menu
			class="select-none w-full max-w-[200px] rounded-md px-1 py-1 border border-gray-100 dark:border-gray-800 z-[10060] bg-white dark:bg-gray-850 dark:text-white shadow-md"
			sideOffset={8}
			side="bottom"
			align="end"
			transition={(e) => fade(e, { duration: 100 })}
		>
			<!-- <DropdownMenu.Item draggable="false"
				class="flex gap-2 items-center px-3 py-1.5 text-sm  cursor-pointer dark:hover:bg-gray-800 rounded-sm"
				on:click={async () => {
					await showSettings.set(!$showSettings);
				}}
			>
				<svg
					xmlns="http://www.w3.org/2000/svg"
					fill="none"
					viewBox="0 0 24 24"
					stroke-width="1.5"
					stroke="currentColor"
					class="size-4"
				>
					<path
						stroke-linecap="round"
						stroke-linejoin="round"
						d="M9.594 3.94c.09-.542.56-.94 1.11-.94h2.593c.55 0 1.02.398 1.11.94l.213 1.281c.063.374.313.686.645.87.074.04.147.083.22.127.325.196.72.257 1.075.124l1.217-.456a1.125 1.125 0 0 1 1.37.49l1.296 2.247a1.125 1.125 0 0 1-.26 1.431l-1.003.827c-.293.241-.438.613-.43.992a7.723 7.723 0 0 1 0 .255c-.008.378.137.75.43.991l1.004.827c.424.35.534.955.26 1.43l-1.298 2.247a1.125 1.125 0 0 1-1.369.491l-1.217-.456c-.355-.133-.75-.072-1.076.124a6.47 6.47 0 0 1-.22.128c-.331.183-.581.495-.644.869l-.213 1.281c-.09.543-.56.94-1.11.94h-2.594c-.55 0-1.019-.398-1.11-.94l-.213-1.281c-.062-.374-.312-.686-.644-.87a6.52 6.52 0 0 1-.22-.127c-.325-.196-.72-.257-1.076-.124l-1.217.456a1.125 1.125 0 0 1-1.369-.49l-1.297-2.247a1.125 1.125 0 0 1 .26-1.431l1.004-.827c.292-.24.437-.613.43-.991a6.932 6.932 0 0 1 0-.255c.007-.38-.138-.751-.43-.992l-1.004-.827a1.125 1.125 0 0 1-.26-1.43l1.297-2.247a1.125 1.125 0 0 1 1.37-.491l1.216.456c.356.133.751.072 1.076-.124.072-.044.146-.086.22-.128.332-.183.582-.495.644-.869l.214-1.28Z"
					/>
					<path
						stroke-linecap="round"
						stroke-linejoin="round"
						d="M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z"
					/>
				</svg>
				<div class="flex items-center">{$i18n.t('Settings')}</div>
			</DropdownMenu.Item> -->

			<DropdownMenu.Sub bind:open={downloadOpen}>
				<DropdownMenu.SubTrigger
					bind:el={downloadTrigger}
					draggable="false"
					class="flex gap-2 items-center px-3 py-1.5 text-sm cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-sm select-none w-full"
				>
					<svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="2" stroke="currentColor" class="size-4">
						<path stroke-linecap="round" stroke-linejoin="round" d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2M7 11l5 5 5-5M12 4v12" />
					</svg>
					<div class="flex items-center">{$i18n.t('Download')}</div>
				</DropdownMenu.SubTrigger>
				<DropdownMenu.SubContent
					bind:el={downloadPanel}
					class="select-none w-full rounded-md p-1 z-[10060] bg-white dark:bg-gray-850 dark:text-white border border-gray-100 dark:border-gray-800 shadow-md max-h-52 overflow-y-auto scrollbar-hidden"
					sideOffset={8}
				>
					{#if $user?.role === 'admin' || ($user.permissions?.chat?.export ?? true)}
						<DropdownMenu.Item
							draggable="false"
							class="flex gap-2 items-center px-3 py-1.5 text-sm cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-sm select-none w-full"
							on:click={() => { downloadJSONExport(); }}
						>
							<div class="flex items-center line-clamp-1">{$i18n.t('Export chat (.json)')}</div>
						</DropdownMenu.Item>
					{/if}
					<DropdownMenu.Item
						draggable="false"
						class="flex gap-2 items-center px-3 py-1.5 text-sm cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-sm select-none w-full"
						on:click={() => { downloadTxt(); }}
					>
						<div class="flex items-center line-clamp-1">{$i18n.t('Plain text (.txt)')}</div>
					</DropdownMenu.Item>
					<DropdownMenu.Item
						draggable="false"
						class="flex gap-2 items-center px-3 py-1.5 text-sm cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-sm select-none w-full"
						on:click={() => { downloadPdf(); }}
					>
						<div class="flex items-center line-clamp-1">{$i18n.t('PDF document (.pdf)')}</div>
					</DropdownMenu.Item>
				</DropdownMenu.SubContent>
			</DropdownMenu.Sub>

			<DropdownMenu.Item
				draggable="false"
				class="flex gap-2 items-center px-3 py-1.5 text-sm cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-sm select-none w-full"
				id="chat-copy-button"
				on:click={(event) => {
					event.preventDefault();
					void copyConversation(async () => copyToClipboard(await getChatAsText()));
				}}
			>
				{#if $copied}<Check class="size-4" strokeWidth={1.5} aria-hidden="true" />
				{:else}<Clipboard className="size-4" strokeWidth="1.5" />{/if}
				<div class="flex items-center" aria-live="polite">{$i18n.t($copied ? 'Copied' : 'Copy')}</div>
			</DropdownMenu.Item>

		{#if !$temporaryChatEnabled && chat?.id && $folders.length > 0}
			<hr class="border-gray-50/30 dark:border-gray-800/30 my-1" />

			<DropdownMenu.Sub bind:open={moveOpen}>
						<DropdownMenu.SubTrigger
							bind:el={moveTrigger}
							draggable="false"
							class="flex gap-2 items-center px-3 py-1.5 text-sm cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-sm select-none w-full"
						>
							<Folder strokeWidth="1.5" />

							<div class="flex items-center">{$i18n.t('Move')}</div>
						</DropdownMenu.SubTrigger>
						<DropdownMenu.SubContent
							bind:el={movePanel}
							class="select-none w-full max-w-[200px] rounded-md p-1 z-[10060] bg-white dark:bg-gray-850 dark:text-white border border-gray-100 dark:border-gray-800 shadow-md max-h-52 overflow-y-auto scrollbar-hidden"
							side="left"
							sideOffset={8}
						>
							{#each $folders.sort((a, b) => b.updated_at - a.updated_at) as folder}
								{#if folder?.id}
									<DropdownMenu.Item
										draggable="false"
										class="flex gap-2 items-center px-3 py-1.5 text-sm cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-800 rounded-sm overflow-hidden"
										on:click={() => {
											moveChatHandler(chat.id, folder.id);
										}}
									>
										<div class="shrink-0">
											<Folder strokeWidth="1.5" />
										</div>

										<div class="truncate">{folder.name ?? 'Folder'}</div>
									</DropdownMenu.Item>
								{/if}
							{/each}
						</DropdownMenu.SubContent>
					</DropdownMenu.Sub>

		{/if}
		</DropdownMenu.Content>
	</div>
</Dropdown>
