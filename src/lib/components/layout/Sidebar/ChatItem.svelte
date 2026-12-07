<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { goto } from '$app/navigation';
	import { onMount, getContext, createEventDispatcher, tick, onDestroy } from 'svelte';
	import { chatHoverRow } from './chatRowHover';
	const i18n = getContext('i18n');

	const dispatch = createEventDispatcher();

	import { cloneChatById, deleteChatById, getAllTags, getChatById, getChatList, getPinnedChatList, updateChatById, updateChatFolderIdById } from '$lib/apis/chats';
	import {
		chatId,
		chatTitle as _chatTitle,
		chats,
		mobile,
		pinnedChats,
		showSidebar,
		currentChatPage,
		tags,
		selectedFolder,
		activeChatIds
	} from '$lib/stores';

	import ChatMenu from './ChatMenu.svelte';
	import DeleteConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import GarbageBin from '$lib/components/icons/GarbageBin.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import DragGhost from '$lib/components/common/DragGhost.svelte';
	import Document from '$lib/components/icons/Document.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import OfficePin from '$lib/components/icons/OfficePin.svelte';
	import { pendingChatPins, toggleChatPinOptimistically } from '$lib/utils/chatPinActions';
	$: pinPending = $pendingChatPins.includes(id);
	$: isPinned = $pinnedChats.some((item) => item.id === id);
	const togglePin = async () => {
		if (pinPending) return;
		try {
			await toggleChatPinOptimistically(localStorage.token, { id, title, created_at: createdAt });
			dispatch('change');
		} catch (error) {
			toast.error(`${error}`);
		}
	};

	export let className = '';

	export let id;
	export let title;
	export let createdAt: number | null = null;

	export let selected = false;
	$: isCurrentChat = !$selectedFolder && id === $chatId;
	export let shiftKey = false;

	export let onDragEnd: (event: DragEvent) => void = () => {};

	function formatTimeAgo(timestamp: number): string {
		const now = Date.now();
		const diff = now - timestamp * 1000; // timestamp is in seconds

		const seconds = Math.floor(diff / 1000);
		const minutes = Math.floor(seconds / 60);
		const hours = Math.floor(minutes / 60);
		const days = Math.floor(hours / 24);
		const weeks = Math.floor(days / 7);
		const years = Math.floor(days / 365);

		if (years > 0) return $i18n.t('{{COUNT}}y', { COUNT: years, context: 'time_ago' });
		if (weeks > 0) return $i18n.t('{{COUNT}}w', { COUNT: weeks, context: 'time_ago' });
		if (days > 0) return $i18n.t('{{COUNT}}d', { COUNT: days, context: 'time_ago' });
		if (hours > 0) return $i18n.t('{{COUNT}}h', { COUNT: hours, context: 'time_ago' });
		if (minutes > 0) return $i18n.t('{{COUNT}}m', { COUNT: minutes, context: 'time_ago' });
		return $i18n.t('1m', { context: 'time_ago' });
	}

	let chat = null;
	let draggable = true;

	let mouseOver = false;
	let chatMenuOpen = false;

	const loadChat = async () => {
		if (!chat) {
			draggable = false;
			chat = await getChatById(localStorage.token, id);
			draggable = true;
		}
	};

	let confirmEdit = false;

	let chatTitle = title;

	const editChatTitle = async (id, title) => {
		if (title === '') {
			toast.error($i18n.t('Title cannot be an empty string.'));
		} else {
			await updateChatById(localStorage.token, id, {
				title: title
			});

			if (id === $chatId) {
				_chatTitle.set(title);
			}

			currentChatPage.set(1);
			await chats.set(await getChatList(localStorage.token, $currentChatPage));
			await pinnedChats.set(await getPinnedChatList(localStorage.token));

			dispatch('change');
		}
	};

	const cloneChatHandler = async (id) => {
		const res = await cloneChatById(
			localStorage.token,
			id,
			$i18n.t('Clone of {{TITLE}}', {
				TITLE: title
			})
		).catch((error) => {
			toast.error(`${error}`);
			return null;
		});

		if (res) {
			goto(`/c/${res.id}`);

			currentChatPage.set(1);
			await chats.set(await getChatList(localStorage.token, $currentChatPage));
			await pinnedChats.set(await getPinnedChatList(localStorage.token));
		}
	};

	const deleteChatHandler = async (id) => {
		const res = await deleteChatById(localStorage.token, id).catch((error) => {
			toast.error(`${error}`);
			return null;
		});

		if (res) {
			tags.set(await getAllTags(localStorage.token));
			if ($chatId === id) {
				await goto('/');

				await chatId.set('');
				await tick();
			}

			dispatch('change');
		}
	};

	const moveChatHandler = async (chatId, folderId) => {
		if (chatId && folderId) {
			const res = await updateChatFolderIdById(localStorage.token, chatId, folderId).catch(
				(error) => {
					toast.error(`${error}`);
					return null;
				}
			);

			if (res) {
				currentChatPage.set(1);
				await chats.set(await getChatList(localStorage.token, $currentChatPage));
				await pinnedChats.set(await getPinnedChatList(localStorage.token));

				dispatch('change');

				toast.success($i18n.t('Chat moved successfully'));
			}
		} else {
			toast.error($i18n.t('Failed to move chat'));
		}
	};

	let itemElement;

	let generating = false;

	let dragged = false;
	let x = 0;
	let y = 0;

	const dragImage = new Image();
	dragImage.src =
		'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=';

	const onDragStart = (event) => {
		event.stopPropagation();

		event.dataTransfer.setDragImage(dragImage, 0, 0);

		// Set the data to be transferred
		event.dataTransfer.setData('application/x-neve-chat', id);
		event.dataTransfer.setData(
			'text/plain',
			JSON.stringify({
				type: 'chat',
				id: id
			})
		);

		dragged = true;
		itemElement.style.opacity = '0.5'; // Optional: Visual cue to show it's being dragged
	};

	const onDrag = (event) => {
		event.stopPropagation();

		x = event.clientX;
		y = event.clientY;
	};

	const onDragEndHandler = (event) => {
		event.stopPropagation();

		itemElement.style.opacity = '1'; // Reset visual cue after drag
		dragged = false;

		onDragEnd(event);
	};

	const finishRenaming = async () => {
		if (!confirmEdit) return;

		const nextTitle = chatTitle;
		confirmEdit = false;
		chatTitle = '';

		if (nextTitle !== title) {
			await editChatTitle(id, nextTitle);
		}
	};

	const onClickOutside = (event) => {
		if (!itemElement.contains(event.target)) {
			void finishRenaming();
		}
	};

	onMount(() => {
		if (itemElement) {
			document.addEventListener('click', onClickOutside, true);

			// Event listener for when dragging starts
			itemElement.addEventListener('dragstart', onDragStart);
			// Event listener for when dragging occurs (optional)
			itemElement.addEventListener('drag', onDrag);
			// Event listener for when dragging ends
			itemElement.addEventListener('dragend', onDragEndHandler);
		}
	});

	onDestroy(() => {
		if (itemElement) {
			document.removeEventListener('click', onClickOutside, true);

			itemElement.removeEventListener('dragstart', onDragStart);
			itemElement.removeEventListener('drag', onDrag);
			itemElement.removeEventListener('dragend', onDragEndHandler);
		}
	});

	let showDeleteConfirm = false;

	const chatTitleInputKeydownHandler = (e) => {
		if (e.key === 'Enter') {
			e.preventDefault();
			e.currentTarget.blur();
		} else if (e.key === 'Escape') {
			e.preventDefault();
			confirmEdit = false;
			chatTitle = '';
		}
	};

	const renameHandler = async () => {
		chatTitle = title;
		confirmEdit = true;

		await tick();

		setTimeout(() => {
			const input = document.getElementById(`chat-title-input-${id}`) as HTMLInputElement | null;
			if (input) {
				input.focus();
				input.select();
			}
		}, 0);
	};

</script>


<DeleteConfirmDialog
	bind:show={showDeleteConfirm}
	animated={false}
	title={$i18n.t('Delete chat?')}
	on:confirm={() => {
		deleteChatHandler(id);
	}}
>
	<div class=" text-sm text-gray-500 flex-1 line-clamp-3">
		{$i18n.t('This will delete')} <span class="  font-semibold">{title}</span>.
	</div>
</DeleteConfirmDialog>

{#if dragged && x && y}
	<DragGhost {x} {y}>
		<div class=" bg-black/80 backdrop-blur-2xl px-2 py-1 rounded-lg w-fit max-w-40">
			<div class="flex items-center gap-1">
				<Document className=" size-[18px]" strokeWidth="2" />
				<div class=" text-xs text-white line-clamp-1">
					{title}
				</div>
			</div>
		</div>
	</DragGhost>
{/if}

<div
	id="sidebar-chat-group"
	data-sidebar-chat-row
	class:row-hovered={mouseOver}
	class:menu-open={chatMenuOpen}
	use:chatHoverRow={(over) => { mouseOver = over; }}
	bind:this={itemElement}
	class=" w-full {className} relative group mb-0.5"
	draggable={!confirmEdit}
>
	{#if confirmEdit}
		<div
			id="sidebar-chat-item"
			class=" w-full flex items-center justify-between rounded-lg px-[11px] py-[6px] {isCurrentChat ||
			confirmEdit
				? 'bg-gray-100 dark:bg-gray-800 selected'
				: selected
					? 'bg-gray-100 dark:bg-gray-800 selected'
					: ''}  whitespace-nowrap text-ellipsis relative {generating
				? 'cursor-not-allowed'
				: ''}"
		>
			<input
				id="chat-title-input-{id}"
				bind:value={chatTitle}
				class="sidebar-entry-title m-0 block h-5 w-full border-0 bg-transparent p-0 leading-5 outline-hidden"
				placeholder={generating ? $i18n.t('Generating...') : ''}
				disabled={generating}
				on:keydown={chatTitleInputKeydownHandler}
				on:blur={async () => {
					await finishRenaming();
				}}
			/>
		</div>
	{:else}
		<a
			id="sidebar-chat-item"
			class=" w-full flex items-center justify-between rounded-lg px-[11px] py-[6px] {isCurrentChat ||
			confirmEdit
				? 'bg-gray-100 dark:bg-gray-800 selected'
				: selected
					? 'bg-gray-100 dark:bg-gray-800 selected'
					: chatMenuOpen ? 'bg-gray-100 dark:bg-gray-800 selected'
					: mouseOver ? 'bg-gray-100 dark:bg-gray-800' : ''}  whitespace-nowrap text-ellipsis"
			href="/c/{id}"
			on:click={() => {
				dispatch('select');

				if ($selectedFolder) {
					selectedFolder.set(null);
				}

				if ($mobile) {
					showSidebar.set(false);
				}
			}}
			on:dblclick={async (e) => {
				e.preventDefault();
				e.stopPropagation();

				renameHandler();
			}}
			on:focus={(e) => {}}
			draggable="false"
		>
			<div class="flex min-h-5 flex-1 items-center w-full min-w-0">
				<div dir="auto" class="sidebar-entry-title block h-5 w-full overflow-hidden text-left leading-5 truncate {$activeChatIds.has(id) && !mouseOver && !chatMenuOpen && !selected && id !== $chatId ? 'sidebar-chat-title-fade' : ''}">
					{title}
				</div>
			</div>


		</a>
	{/if}

	{#if !confirmEdit}
		<!-- svelte-ignore a11y-no-static-element-interactions -->
		<div
		id="sidebar-chat-item-menu"
		class="sidebar-chat-actions
        {isCurrentChat
			? 'from-gray-100 dark:from-gray-800 selected'
			: selected
				? 'from-gray-100 dark:from-gray-800 selected'
				: $activeChatIds.has(id) && !mouseOver && !chatMenuOpen
					? 'from-transparent'
					: $activeChatIds.has(id) && mouseOver
						? 'from-gray-100 dark:from-gray-800'
						: 'from-gray-100 dark:from-gray-800'}
            absolute {className === 'pr-2'
			? 'right-[6px]'
			: 'right-0.5'} top-0 bottom-0 flex items-center pr-0.5 mr-1 pl-5 bg-linear-to-l from-80%
              to-transparent"
	>
		{#if shiftKey && mouseOver && !chatMenuOpen}
			<div class=" flex items-center self-center space-x-1.5">
				<Tooltip content={$i18n.t('Delete')}>
					<button
						class=" self-center dark:hover:text-white transition"
						on:click={() => {
							deleteChatHandler(id);
						}}
						type="button"
					>
						<GarbageBin strokeWidth="2" />
					</button>
				</Tooltip>
			</div>
		{:else}
			{#if $activeChatIds.has(id) && !mouseOver && !chatMenuOpen}
				<div class="flex self-center z-10 items-center">
					<Spinner className="size-3" />
				</div>
			{:else}
			<div class="flex self-center z-10 items-center gap-1">
				<Tooltip content={$i18n.t(isPinned ? 'Unpin' : 'Pin')}>
					<button type="button" aria-label={$i18n.t(isPinned ? 'Unpin' : 'Pin')} aria-pressed={isPinned} disabled={pinPending} class="grid size-5 place-items-center dark:hover:text-white transition" on:click={togglePin}>
						<OfficePin className="sidebar-chat-action-icon size-[0.84375rem]" filled={isPinned} />
					</button>
				</Tooltip>
				<ChatMenu
					bind:show={chatMenuOpen}
					chatId={id}
					cloneChatHandler={() => {
						cloneChatHandler(id);
					}}
					{moveChatHandler}
					{renameHandler}
					deleteHandler={() => {
						showDeleteConfirm = true;
					}}
					onClose={() => {
						dispatch('unselect');
					}}
					on:change={async () => {
						dispatch('change');
					}}
					on:tag={(e) => {
						dispatch('tag', e.detail);
					}}
				>
					<button
						aria-label="Chat Menu"
						class="relative left-[2px] grid size-5 place-items-center self-center dark:hover:text-white transition m-0 p-0"
						on:click={() => {
							dispatch('select');
						}}
					>
						<svg
							xmlns="http://www.w3.org/2000/svg"
							viewBox="0 0 16 16"
							fill="currentColor"
							class="sidebar-chat-action-icon size-[0.84375rem]"
						>
							<path
								d="M2 8a1.5 1.5 0 1 1 3 0 1.5 1.5 0 0 1-3 0ZM6.5 8a1.5 1.5 0 1 1 3 0 1.5 1.5 0 0 1-3 0ZM12.5 6.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3Z"
							/>
						</svg>
					</button>
				</ChatMenu>

				{#if id === $chatId}
					<!-- Shortcut support using "delete-chat-button" id -->
					<button
						id="delete-chat-button"
						class="hidden"
						on:click={() => {
							showDeleteConfirm = true;
						}}
					>
						<svg
							xmlns="http://www.w3.org/2000/svg"
							viewBox="0 0 16 16"
							fill="currentColor"
							class="w-4 h-4"
						>
							<path
								d="M2 8a1.5 1.5 0 1 1 3 0 1.5 1.5 0 0 1-3 0ZM6.5 8a1.5 1.5 0 1 1 3 0 1.5 1.5 0 0 1-3 0ZM12.5 6.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3Z"
							/>
						</svg>
					</button>
				{/if}
			</div>
			{/if}
		{/if}
		</div>
	{/if}
</div>

<style>
	.sidebar-entry-title {
		position: relative;
		top: -1px;
		transform: none;
	}
	.sidebar-chat-actions :global(.sidebar-chat-action-icon) { transform: translateY(0.5px); }
	@media (max-width: 767px) {
		:global(#sidebar) .sidebar-chat-actions {
			background: transparent;
			background-image: none;
			opacity: 1;
			visibility: visible;
			pointer-events: auto;
			padding: 0;
			margin: 0;
			right: calc(0.25rem - 2px);
			color: var(--color-gray-500);
		}
		:global(#sidebar-chat-item) { padding-right: 4.75rem; min-height: 44px; align-items: center; }
		.sidebar-chat-actions :global(button:not(.hidden)) { width: 32px; height: 40px; display: grid; place-items: center; }
		.sidebar-chat-title-fade { mask-image: none; -webkit-mask-image: none; }
		:global(.dark #sidebar) .sidebar-chat-actions { color: var(--color-gray-400); }
	}
	@media (max-width: 767px) and (hover: none) {
		:global(#sidebar) .sidebar-chat-actions { opacity: 1; pointer-events: auto; }
		.sidebar-chat-actions :global(button:not(.hidden)) { min-width: 28px; min-height: 36px; }
	}
	.sidebar-chat-actions { visibility: visible; opacity: 0; pointer-events: none; }
	.row-hovered .sidebar-chat-actions, .menu-open .sidebar-chat-actions { opacity: 1; pointer-events: auto; }
	.sidebar-chat-actions:has(:global(.size-3)) { opacity: 1; }
	.sidebar-chat-title-fade {
		-webkit-mask-image: linear-gradient(to right, #000 calc(100% - 3rem), transparent calc(100% - 1rem));
		mask-image: linear-gradient(to right, #000 calc(100% - 3rem), transparent calc(100% - 1rem));
	}
</style>
