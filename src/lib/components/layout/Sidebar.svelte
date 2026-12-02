<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { trackChatHover } from './Sidebar/chatRowHover';
	import { v4 as uuidv4 } from 'uuid';

	import { goto } from '$app/navigation';
	import { user, chats, chatId, tags, folders as _folders, showSidebar, showSearch, mobile, pinnedChats, scrollPaginationEnabled, currentChatPage, temporaryChatEnabled, socket, config, isApp, selectedFolder, NEVEAI_NAME, sidebarWidth, activeChatIds } from '$lib/stores';
	import { onMount, getContext, tick } from 'svelte';

	const i18n = getContext('i18n');

	import {
		getChatList,
		getAllTags,
		getPinnedChatList,
		toggleChatPinnedStatusById,
		getChatById,
		updateChatFolderIdById,
		importChats
	} from '$lib/apis/chats';
	import { createNewFolder, getFolders, updateFolderParentIdById } from '$lib/apis/folders';
	import { checkActiveChats } from '$lib/apis/tasks';
	import { NEVEAI_API_BASE_URL } from '$lib/constants';
	import { generateInitialsImage } from '$lib/utils';
	import { getUserDisplayName } from '$lib/utils/user';

	import UserMenu from './Sidebar/UserMenu.svelte';
	import ChatItem from './Sidebar/ChatItem.svelte';
	import Loader from '../common/Loader.svelte';
	import Folder from '../common/Folder.svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import Folders from './Sidebar/Folders.svelte';
	import PencilSquare from '../icons/PencilSquare.svelte';
	import Search from '../icons/Search.svelte';
	import Library from '../icons/Library.svelte';
	import Blocks from '../icons/Blocks.svelte';
	import { showLocalModelsModal } from '$lib/stores';
	import SearchModal from './SearchModal.svelte';
	import FolderModal from './Sidebar/Folders/FolderModal.svelte';
	import Sidebar from '../icons/Sidebar.svelte';
	import HotkeyHint from '../common/HotkeyHint.svelte';
	import ChatSortMenu from './Sidebar/ChatSortMenu.svelte';
	import { getSidebarChatSort, saveSidebarChatSort, sortSidebarChats, type SidebarChatSort } from '$lib/utils/sidebarChatSort';


	function listEdgeFades(node: HTMLElement) {
		const frame = node.parentElement!;
		const update = () => {
			const { scrollTop, scrollHeight, clientHeight } = node;
			const distance = Math.max(1, parseFloat(getComputedStyle(node).fontSize));
			for (const [edge, pixels] of [['top', scrollTop], ['bottom', scrollHeight - clientHeight - scrollTop]] as const) {
				const value = String(pixels <= 1 ? 0 : Math.min(1, pixels / distance));
				const property = '--fade-' + edge;
				if (frame.style.getPropertyValue(property) !== value) frame.style.setProperty(property, value);
			}
		};
		const observer = new ResizeObserver(update);
		observer.observe(node);
		observer.observe(node.firstElementChild!);
		node.addEventListener('scroll', update, { passive: true });
		update();
		return { destroy() { observer.disconnect(); node.removeEventListener('scroll', update); } };
	}

	let navElement;
	let shiftKey = false;

	let selectedChatId = null;
	$: if ($selectedFolder) selectedChatId = null;
	const USER_NAME_MAX_LENGTH = 21;
	const getLimitedUserName = (name?: string | null) =>
		getUserDisplayName(name).slice(0, USER_NAME_MAX_LENGTH);

	// Pagination variables
	let chatListLoading = false;
	let allChatsLoaded = false;
	let chatSort: SidebarChatSort = 'recent';
	let chatListGeneration = 0;
	$: sortedChats = sortSidebarChats($chats ?? [], chatSort);
	const changeChatSort = async (order: SidebarChatSort) => {
		if (order === chatSort) return;
		chatSort = order;
		saveSidebarChatSort(order);
		await refreshChats();
	};

	let showCreateFolderModal = false;


	let showFolders = false;
	let showChats = true;

	let folders: Record<string, any> = {};
	let folderRegistry = {};

	let newFolderId = null;

	let _prevSelectedFolderId: string | null = null;
	$: {
		const _sfId = $selectedFolder?.id ?? null;
		if (_sfId !== _prevSelectedFolderId) {
			_prevSelectedFolderId = _sfId;
			if ($selectedFolder) {
				initFolders();
			}
		} else if (_sfId && folders[_sfId]) {
			const _cur = folders[_sfId];
			if (_cur.meta !== $selectedFolder.meta || _cur.name !== $selectedFolder.name) {
				folders[_sfId] = { ..._cur, meta: $selectedFolder.meta, name: $selectedFolder.name };
			}
		}
	}

	const initFolders = async () => {
		if ($config?.features?.enable_folders === false) {
			return;
		}

		const folderList = await getFolders(localStorage.token).catch((error) => {
			return [];
		});
		_folders.set(folderList.sort((a, b) => b.updated_at - a.updated_at));

		folders = {};

		// First pass: Initialize all folder entries
		for (const folder of folderList) {
			// Ensure folder is added to folders with its data
			folders[folder.id] = { ...(folders[folder.id] || {}), ...folder };

			if (newFolderId && folder.id === newFolderId) {
				folders[folder.id].new = true;
				newFolderId = null;
			}
		}

		// Second pass: Tie child folders to their parents
		for (const folder of folderList) {
			if (folder.parent_id) {
				// Ensure the parent folder is initialized if it doesn't exist
				if (!folders[folder.parent_id]) {
					folders[folder.parent_id] = {}; // Create a placeholder if not already present
				}

				// Initialize childrenIds array if it doesn't exist and add the current folder id
				folders[folder.parent_id].childrenIds = folders[folder.parent_id].childrenIds
					? [...folders[folder.parent_id].childrenIds, folder.id]
					: [folder.id];

				// Sort the children by updated_at field
				folders[folder.parent_id].childrenIds.sort((a, b) => {
					return folders[b].updated_at - folders[a].updated_at;
				});
			}
		}
	};

	const createFolder = async ({ name, data, parent_id }) => {
		name = (name ?? '').trim().slice(0, 60);
		if (!name) {
			toast.error($i18n.t('Folder name cannot be empty.'));
			return;
		}

		// Check for duplicate names in the same parent
		const siblings = Object.values(folders).filter((folder) => folder.parent_id === parent_id);
		if (siblings.find((folder) => folder.name.toLowerCase() === name.toLowerCase())) {
			// If a folder with the same name already exists, append a number to the name
			let i = 1;
			let candidate = name;
			while (
				siblings.find((folder) => folder.name.toLowerCase() === candidate.toLowerCase())
			) {
				const suffix = ` ${i}`;
				candidate = `${name.slice(0, 60 - suffix.length).trimEnd()}${suffix}`;
				i++;
			}

			name = candidate;
		}

		// Add a dummy folder to the list to show the user that the folder is being created
		const tempId = uuidv4();
		folders = {
			...folders,
			[tempId]: {
				id: tempId,
				name: name,
				parent_id: parent_id,
				created_at: Date.now(),
				updated_at: Date.now()
			}
		};

		const res = await createNewFolder(localStorage.token, {
			name,
			data,
			parent_id
		}).catch((error) => {
			toast.error(`${error}`);
			return null;
		});

		if (res) {
			// newFolderId = res.id;
			await initFolders();
			showFolders = true;
		}
	};

	const refreshChats = async () => {
		const generation = ++chatListGeneration;
		currentChatPage.set(1);
		allChatsLoaded = false;
		scrollPaginationEnabled.set(false);
		chatListLoading = true;
		try {
			const items = await getChatList(localStorage.token, 1);
			if (generation !== chatListGeneration) return;
			chats.set(items);
			allChatsLoaded = items.length === 0;
		} catch (error) {
			console.error('Failed to load chat list:', error);
			if (generation === chatListGeneration) allChatsLoaded = true;
		} finally {
			if (generation === chatListGeneration) {
				chatListLoading = false;
				scrollPaginationEnabled.set(true);
			}
		}
	};

	const initChatList = async () => {

		initFolders();

		// Run all three API calls in parallel with individual error handling
		await Promise.all([
			(async () => {
				try {
					const _tags = await getAllTags(localStorage.token);
					tags.set(_tags);
				} catch (e) {
					console.error('Failed to load tags:', e);
				}
			})(),
			(async () => {
				try {
					const _pinnedChats = await getPinnedChatList(localStorage.token);
					pinnedChats.set(_pinnedChats);
				} catch (e) {
					console.error('Failed to load pinned chats:', e);
					pinnedChats.set([]);
				}
			})(),
			refreshChats()
		]);
	};

	const loadMoreChats = async () => {
		if (chatListLoading || allChatsLoaded || !$scrollPaginationEnabled) return;
		const generation = chatListGeneration;
		const page = $currentChatPage + 1;
		chatListLoading = true;
		try {
			const items = await getChatList(localStorage.token, page);
			if (generation !== chatListGeneration) return;
			currentChatPage.set(page);
			allChatsLoaded = items.length === 0;
			if (allChatsLoaded) return;
			chats.set([...new Map([...($chats ?? []), ...items].map(item => [item.id, item])).values()]);
		} catch (error) {
			console.error('Failed to load more chats:', error);
		} finally {
			if (generation === chatListGeneration) chatListLoading = false;
		}
	};

	const importChatHandler = async (items, pinned = false, folderId = null) => {
		console.log('importChatHandler', items, pinned, folderId);
		for (const item of items) {
			console.log(item);
			if (item.chat) {
				await importChats(localStorage.token, [
					{
						chat: item.chat,
						meta: item?.meta ?? {},
						pinned: pinned,
						folder_id: folderId,
						created_at: item?.created_at ?? null,
						updated_at: item?.updated_at ?? null
					}
				]);
			}
		}

		initChatList();
	};

	const inputFilesHandler = async (files) => {
		console.log(files);

		for (const file of files) {
			const reader = new FileReader();
			reader.onload = async (e) => {
				const content = String(e.target?.result ?? '');

				try {
					const chatItems = JSON.parse(content);
					importChatHandler(chatItems);
				} catch {
					toast.error($i18n.t(`Invalid file format.`));
				}
			};

			reader.readAsText(file);
		}
	};

	const tagEventHandler = async (type, tagName, chatId) => {
		console.log(type, tagName, chatId);
		if (type === 'delete') {
			initChatList();
		} else if (type === 'add') {
			initChatList();
		}
	};

	let draggedOver = false;

	const onDragOver = (e) => {
		e.preventDefault();

		// Check if a file is being draggedOver.
		if (e.dataTransfer?.types?.includes('Files')) {
			draggedOver = true;
		} else {
			draggedOver = false;
		}
	};

	const onDragLeave = () => {
		draggedOver = false;
	};

	const onDrop = async (e) => {
		e.preventDefault();
		console.log(e); // Log the drop event

		// Perform file drop check and handle it accordingly
		if (e.dataTransfer?.files) {
			const inputFiles = Array.from(e.dataTransfer?.files);

			if (inputFiles && inputFiles.length > 0) {
				console.log(inputFiles); // Log the dropped files
				inputFilesHandler(inputFiles); // Handle the dropped files
			}
		}

		draggedOver = false; // Reset draggedOver status after drop
	};

	let touchstart;
	let touchend;

	function checkDirection() {
		const screenWidth = window.innerWidth;
		const swipeDistance = Math.abs(touchend.screenX - touchstart.screenX);
		if (touchstart.clientX < 40 && swipeDistance >= screenWidth / 8) {
			if (touchend.screenX < touchstart.screenX) {
				showSidebar.set(false);
			}
			if (touchend.screenX > touchstart.screenX) {
				showSidebar.set(true);
			}
		}
	}

	const onTouchStart = (e) => {
		touchstart = e.changedTouches[0];
		console.log(touchstart.clientX);
	};

	const onTouchEnd = (e) => {
		touchend = e.changedTouches[0];
		checkDirection();
	};

	const onKeyDown = (e) => {
		if (e.key === 'Shift') {
			shiftKey = true;
		}
	};

	const onKeyUp = (e) => {
		if (e.key === 'Shift') {
			shiftKey = false;
		}
	};

	const onFocus = () => {};

	const onBlur = () => {
		shiftKey = false;
		selectedChatId = null;
	};

	const MIN_WIDTH = 220;
	const MAX_WIDTH = 480;

	let isResizing = false;

	let startWidth = 0;
	let startClientX = 0;

	const resizeStartHandler = (e: MouseEvent) => {
		if ($mobile) return;
		isResizing = true;

		startClientX = e.clientX;
		startWidth = $sidebarWidth ?? 276;

		document.body.style.userSelect = 'none';
	};

	const resizeEndHandler = () => {
		if (!isResizing) return;
		isResizing = false;

		document.body.style.userSelect = '';
		localStorage.setItem('sidebarWidth', String($sidebarWidth));
	};

	const resizeSidebarHandler = (endClientX) => {
		const dx = endClientX - startClientX;
		const newSidebarWidth = Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, startWidth + dx));

		sidebarWidth.set(newSidebarWidth);
		document.documentElement.style.setProperty('--sidebar-width', `${newSidebarWidth}px`);
	};

	onMount(() => {
		chatSort = getSidebarChatSort();
		// Clear any stale collapsed state for the sidebar-chats folder
		localStorage.removeItem('sidebar-chats-folder-state');

		try {
			const width = Number(localStorage.getItem('sidebarWidth'));
			if (!Number.isNaN(width) && width >= MIN_WIDTH && width <= MAX_WIDTH) {
				sidebarWidth.set(width === 260 ? 276 : width);
			}
		} catch {}

		document.documentElement.style.setProperty('--sidebar-width', `${$sidebarWidth}px`);
		sidebarWidth.subscribe((w) => {
			document.documentElement.style.setProperty('--sidebar-width', `${w}px`);
		});

		let desktopSidebarOpen = localStorage.sidebar !== 'false';
		let applyingResponsiveState = false;
		const desktopShell =
			new URLSearchParams(window.location.search).has('neve-desktop') ||
			sessionStorage.getItem('neve-desktop-window') === '1';
		const sidebarStartupFixKey = 'neve-sidebar-startup-fix-v1';
		if (desktopShell && localStorage.getItem(sidebarStartupFixKey) !== '1') {
			desktopSidebarOpen = true;
			localStorage.sidebar = 'true';
			localStorage.setItem(sidebarStartupFixKey, '1');
		}

		showSidebar.set($mobile ? false : desktopSidebarOpen);

		const unsubscribers = [
			mobile.subscribe((value) => {
				applyingResponsiveState = true;
				showSidebar.set(value ? false : desktopSidebarOpen);
				applyingResponsiveState = false;

				if ($showSidebar && !value) {
					const navElement = document.getElementsByTagName('nav')[0];
					if (navElement) {
						navElement.style['-webkit-app-region'] = 'drag';
					}
				}
			}),
			showSidebar.subscribe(async (value) => {
				if (!$mobile && !applyingResponsiveState) {
					desktopSidebarOpen = value;
					localStorage.sidebar = String(value);
				}

				// nav element is not available on the first render
				const navElement = document.getElementsByTagName('nav')[0];

				if (navElement) {
					if ($mobile) {
						if (!value) {
							navElement.style['-webkit-app-region'] = 'drag';
						} else {
							navElement.style['-webkit-app-region'] = 'no-drag';
						}
					} else {
						navElement.style['-webkit-app-region'] = 'drag';
					}
				}

				if (value) {
					try {
						// Only fetch chat list if not already loaded to avoid flickering
						if (!$chats || $chats.length === 0) {
							await initChatList();
						}

						// Check which chats have active tasks
						const allChatIds = [...($chats ?? []).map((c) => c.id), ...($pinnedChats ?? []).map((c) => c.id)];
						if (allChatIds.length > 0) {
							try {
								const res = await checkActiveChats(localStorage.token, allChatIds);
								activeChatIds.set(new Set(res.active_chat_ids || []));
							} catch (e) {
								console.debug('Failed to check active chats:', e);
							}
						}
					} catch (e) {
						console.error('Failed to initialize sidebar data:', e);
					}
				}
			})
		];

		window.addEventListener('keydown', onKeyDown);
		window.addEventListener('keyup', onKeyUp);

		window.addEventListener('touchstart', onTouchStart);
		window.addEventListener('touchend', onTouchEnd);

		window.addEventListener('focus', onFocus);
		window.addEventListener('blur', onBlur);

		const dropZone = document.getElementById('sidebar');
		if (dropZone) {
			dropZone.addEventListener('dragover', onDragOver);
			dropZone.addEventListener('drop', onDrop);
			dropZone.addEventListener('dragleave', onDragLeave);
		}

		const socketInstance = $socket;
		socketInstance?.on('events', chatActiveEventHandler);

		// Always pre-load chat list data regardless of sidebar visibility
		if (!$showSidebar && localStorage.token) {
			initChatList().catch((e) => console.error('Failed to pre-load chat list:', e));
		}

		return () => {
			unsubscribers.forEach((unsubscriber) => unsubscriber());

			window.removeEventListener('keydown', onKeyDown);
			window.removeEventListener('keyup', onKeyUp);

			window.removeEventListener('touchstart', onTouchStart);
			window.removeEventListener('touchend', onTouchEnd);

			window.removeEventListener('focus', onFocus);
			window.removeEventListener('blur', onBlur);

			if (dropZone) {
				dropZone.removeEventListener('dragover', onDragOver);
				dropZone.removeEventListener('drop', onDrop);
				dropZone.removeEventListener('dragleave', onDragLeave);
			}

			socketInstance?.off('events', chatActiveEventHandler);
		};
	});

	// Handler for chat:active events (defined outside onMount for proper cleanup)
	const chatActiveEventHandler = (event: {
		chat_id: string;
		message_id: string;
		data: { type: string; data: any };
	}) => {
		if (event.data?.type === 'chat:active') {
			const { active } = event.data.data;
			activeChatIds.update((ids) => {
				const newSet = new Set(ids);
				if (active) {
					newSet.add(event.chat_id);
				} else {
					newSet.delete(event.chat_id);
				}
				return newSet;
			});
		}
	};

	const newChatHandler = async () => {
		selectedChatId = null;
		selectedFolder.set(null);

		if ($user?.role !== 'admin' && $user?.permissions?.chat?.temporary_enforced) {
			await temporaryChatEnabled.set(true);
		} else {
			await temporaryChatEnabled.set(false);
		}

		setTimeout(() => {
			if ($mobile) {
				showSidebar.set(false);
			}
		}, 0);
	};

	const itemClickHandler = async () => {
		selectedChatId = null;
		chatId.set('');

		if ($mobile) {
			showSidebar.set(false);
		}

		await tick();
	};

	const libraryClickHandler = async () => {
		selectedChatId = null;
		selectedFolder.set(null);
		chatId.set('');
		if ($mobile) showSidebar.set(false);
		await tick();
	};

	const isWindows = /Windows/i.test(navigator.userAgent);
</script>

<FolderModal
	bind:show={showCreateFolderModal}
	onSubmit={async (folder) => {
		await createFolder(folder);
		showCreateFolderModal = false;
	}}
/>

<!-- svelte-ignore a11y-no-static-element-interactions -->

{#if $showSidebar && $mobile}
	<div
		class=" {$isApp
			? ' ml-[4.5rem]'
			: ''} fixed z-40 top-0 right-0 left-0 bottom-0 bg-black/60 w-full min-h-screen h-screen flex justify-center overflow-hidden overscroll-contain"
		on:mousedown={() => {
			showSidebar.set(!$showSidebar);
		}}
	/>
{/if}

<SearchModal
	bind:show={$showSearch}
	onClose={() => {
		if ($mobile) {
			showSidebar.set(false);
		}
	}}
/>

<button
	id="sidebar-new-chat-button"
	class="hidden"
	on:click={() => {
		goto('/');
		newChatHandler();
	}}
/>

<svelte:window
	on:mousemove={(e) => {
		if (!isResizing) return;
		resizeSidebarHandler(e.clientX);
	}}
	on:mouseup={() => {
		resizeEndHandler();
	}}
/>

{#if !$mobile && !$showSidebar}
	<div
		class=" pt-[7px] pb-2 px-2 flex flex-col justify-between text-black dark:text-white bg-gray-50 dark:bg-gray-850 hover:bg-gray-50/30 dark:hover:bg-gray-800/30 h-full z-10 transition-all border-e-[0.5px] border-gray-50 dark:border-gray-850/30"
		id="sidebar"
	>
		<button
			class="flex flex-col flex-1 {isWindows ? 'cursor-pointer' : 'cursor-[e-resize]'}"
			on:click={async () => {
				showSidebar.set(!$showSidebar);
			}}
		>
			<div class="pb-1.5">
				<Tooltip
					content={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}
					placement="right"
				>
					<button
						class="flex rounded-xl hover:bg-gray-100 dark:hover:bg-gray-800 transition group {isWindows
							? 'cursor-pointer'
							: 'cursor-[e-resize]'}"
						aria-label={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}
					>
						<div class=" self-center flex items-center justify-center size-9">
							<Sidebar className="size-5" />
						</div>
					</button>
				</Tooltip>
			</div>

			<div class="-mt-[0.5px]">
				<div class="">
					<Tooltip content={$i18n.t('New Chat')} placement="right">
						<a
							class=" cursor-pointer flex rounded-xl hover:bg-gray-100 dark:hover:bg-gray-800 transition group"
							href="/"
							draggable="false"
							on:click={async (e) => {
								e.stopImmediatePropagation();
								e.preventDefault();

								goto('/');
								newChatHandler();
							}}
							aria-label={$i18n.t('New Chat')}
						>
							<div class=" self-center flex items-center justify-center size-9">
								<PencilSquare className="size-4.5" />
							</div>
						</a>
					</Tooltip>
				</div>

				<div>
					<Tooltip content={$i18n.t('Sidebar Search')} placement="right">
						<button
							class=" cursor-pointer flex rounded-xl hover:bg-gray-100 dark:hover:bg-gray-800 transition group"
							on:click={(e) => {
								e.stopImmediatePropagation();
								e.preventDefault();

								showSearch.set(true);
							}}
							draggable="false"
							aria-label={$i18n.t('Sidebar Search')}
						>
							<div class=" self-center flex items-center justify-center size-9">
								<Search className="size-4.5" />
							</div>
						</button>
					</Tooltip>
				</div>

				{#if $user?.role === 'admin'}
					<Tooltip content={$i18n.t('Models')} placement="right">
						<button type="button" aria-label={$i18n.t('Models')} class="flex size-9 items-center justify-center rounded-xl hover:bg-gray-100 dark:hover:bg-gray-800" on:click|stopPropagation={() => { $showLocalModelsModal = true; }}>
							<Blocks className="size-4.5" />
						</button>
					</Tooltip>
				{/if}
				<Tooltip content={$i18n.t('Library')} placement="right">
					<a
						href="/library"
						draggable="false"
						aria-label={$i18n.t('Library')}
						class="flex size-9 items-center justify-center rounded-xl hover:bg-gray-100 dark:hover:bg-gray-800"
						on:click={(event) => {
							event.stopPropagation();
							if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
							event.preventDefault();
							void libraryClickHandler().then(() => goto('/library'));
						}}
					><Library /></a>
				</Tooltip>
			</div>
		</button>

		<div>
			<div>
				<div class=" py-2 flex justify-center items-center">
					{#if $user !== undefined && $user !== null}
						<UserMenu
							let:open={userMenuOpen}
							role={$user?.role}
							on:show={(e) => {
							}}
						>
							<div
								class=" cursor-pointer flex rounded-md hover:bg-gray-100 dark:hover:bg-gray-700/50 transition group {userMenuOpen ? 'bg-gray-100 dark:bg-gray-700/50' : ''}"
							>
								<div class="self-center relative">
									<img
										src={($user?.profile_image_url ?? '').startsWith('data:')
											? $user?.profile_image_url
											: `${NEVEAI_API_BASE_URL}/users/${$user?.id}/profile/image`}
										class=" size-6.5 object-cover rounded-full"
										alt={$i18n.t('Open User Profile Menu')}
										aria-label={$i18n.t('Open User Profile Menu')}
										on:error={(e) => { (e.currentTarget as HTMLImageElement).src = generateInitialsImage($user?.name ?? '?'); }}
									/>

								</div>
							</div>
						</UserMenu>
					{/if}
				</div>
			</div>
		</div>
	</div>
{/if}

<!-- {$i18n.t('New Folder')} -->
<!-- {$i18n.t('Pinned')} -->

	<div
		bind:this={navElement}
		id="sidebar"
		class="h-screen max-h-[100dvh] min-h-screen select-none {$showSidebar
			? 'translate-x-0'
			: '-translate-x-full pointer-events-none'} {$mobile ? 'bg-gray-50 dark:bg-gray-850' : 'sidebar-desktop'} z-50 {$isApp
			? `ml-[4.5rem] md:ml-0 `
			: ''} shrink-0 text-gray-900 dark:text-gray-200 text-sm fixed top-0 left-0 overflow-x-hidden transition-transform duration-[250ms] ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none
        "
		data-state={$showSidebar}
		inert={!$showSidebar}
	>
		<div
			class=" my-auto flex flex-col justify-between h-screen max-h-[100dvh] w-[var(--sidebar-width)] overflow-x-hidden scrollbar-hidden z-50"
		>
			<div
				class="sidebar px-[0.5625rem] pt-2 pb-1.5 flex justify-between space-x-1 text-gray-600 dark:text-gray-400 sticky top-0 z-10"
			>
				<a href="/" class="flex flex-1 px-1.5" on:click={newChatHandler}>
					<div
						id="sidebar-neveai-name"
						class=" self-center text-lg font-bold text-gray-850 dark:text-white font-primary"
					>
						{$NEVEAI_NAME}
					</div>
				</a>
				<Tooltip
					content={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}
					placement="bottom"
				>
					<button
						class="flex rounded-xl size-8.5 justify-center items-center hover:bg-gray-100/50 dark:hover:bg-gray-800/50 transition {isWindows
							? 'cursor-pointer'
							: 'cursor-[w-resize]'}"
						on:click={() => {
							showSidebar.set(!$showSidebar);
						}}
						aria-label={$showSidebar ? $i18n.t('Close Sidebar') : $i18n.t('Open Sidebar')}
					>
						<div class=" self-center p-1.5">
							<Sidebar />
						</div>
					</button>
				</Tooltip>

			</div>

			<div class="shrink-0 pt-2 pb-0.5">
				<div class="px-[0.4375rem] flex justify-center text-gray-800 dark:text-gray-200">
					<a
						id="sidebar-new-chat-button"
						class="group grow flex items-center space-x-3 rounded-lg px-2.5 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-800 transition outline-none"
						href="/"
						draggable="false"
						on:click={newChatHandler}
						aria-label={$i18n.t('New Chat')}
					>
						<div class="self-center">
							<PencilSquare className=" size-4.5" strokeWidth="2" />
						</div>

						<div class="flex flex-1 self-center translate-y-[0.5px]">
							<div class=" self-center text-sm">{$i18n.t('New Chat')}</div>
							<HotkeyHint name="newChat" className="ml-auto group-hover:visible invisible" />
						</div>
					</a>
				</div>
			</div>


				<div class="pb-0.5">
					<div class="px-[0.4375rem] flex justify-center text-gray-800 dark:text-gray-200">
						<button
							id="sidebar-search-button"
							class="group grow flex items-center space-x-3 rounded-lg px-2.5 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-800 transition outline-none"
							on:click={() => {
								showSearch.set(true);
							}}
							draggable="false"
							aria-label={$i18n.t('Sidebar Search')}
						>
							<div class="self-center">
								<Search strokeWidth="2" className="size-4.5" />
							</div>

							<div class="flex flex-1 self-center translate-y-[0.5px]">
								<div class=" self-center text-sm">{$i18n.t('Sidebar Search')}</div>
							</div>
							<HotkeyHint name="search" className=" group-hover:visible invisible" />
						</button>
					</div>

				</div>

				{#if $user?.role === 'admin'}
					<div class="px-[0.4375rem] pb-0.5 flex text-gray-800 dark:text-gray-200">
						<button type="button" aria-label={$i18n.t('Models')} class="grow flex items-center gap-3 rounded-lg px-2.5 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-800 transition outline-none" on:click={() => { $showLocalModelsModal = true; }}>
							<Blocks className="size-4.5" /><span class="text-sm">{$i18n.t('Models')}</span>
						</button>
					</div>
				{/if}
				<div class="px-[0.4375rem] pb-0.5 flex text-gray-800 dark:text-gray-200">
					<a href="/library" draggable="false" class="grow flex items-center gap-3 rounded-lg px-2.5 py-1.5 hover:bg-gray-100 dark:hover:bg-gray-800 transition outline-none" aria-label={$i18n.t('Library')} on:click={libraryClickHandler}>
						<Library /><span class="text-sm">{$i18n.t('Library')}</span>
					</a>
				</div>
			<div class="sidebar-list-frame relative flex min-h-0 flex-1 flex-col">
			<div
				class="sidebar-scroll-fade relative flex min-h-0 flex-col flex-1 overflow-y-auto"
				use:trackChatHover
				use:listEdgeFades
			>
				<div class="flex shrink-0 flex-col pb-1">
				<div class="mt-2"></div>



				{#if $config?.features?.enable_folders && ($user?.role === 'admin' || ($user?.permissions?.features?.folders ?? true))}
					<Folder
						id="sidebar-folders"
						inlineChevron={true}
						headerHover={false}
						bind:open={showFolders}
						className="px-2 mt-0.5"
						name={$i18n.t('Folders')}
						chevron={true}
						onAdd={() => {
							showCreateFolderModal = true;
						}}
						onAddLabel={$i18n.t('New Folder')}
						on:drop={async (e) => {
							const { type, id, item } = e.detail;

							if (type === 'folder') {
								if (folders[id].parent_id === null) {
									return;
								}

								const res = await updateFolderParentIdById(localStorage.token, id, null).catch(
									(error) => {
										toast.error(`${error}`);
										return null;
									}
								);

								if (res) {
									await initFolders();
								}
							}
						}}
					>
						{#if Object.keys(folders).length > 0}
							<div class="pt-1.5">
								<Folders
									bind:folderRegistry
									{folders}
									{shiftKey}
									onDelete={(folderId) => {
										selectedFolder.set(null);
										initChatList();
									}}
									on:update={() => {
										initChatList();
									}}
									on:import={(e) => {
										const { folderId, items } = e.detail;
										importChatHandler(items, false, folderId);
									}}
									on:change={async () => {
										initChatList();
									}}
								/>
							</div>
						{/if}
					</Folder>
				{/if}

				{#if $pinnedChats.length > 0}
					<Folder
						id="sidebar-pinned-chats"
						inlineChevron={true}
						headerHover={false}
						className="px-2 mt-0.5"
						name={$i18n.t('Pinned')}
						chevron={true}
						collapsible={true}
						on:import={(e) => {
							importChatHandler(e.detail, true);
						}}
						on:drop={async (e) => {
							const { type, id, item } = e.detail;

							if (type === 'chat') {
								let chat = await getChatById(localStorage.token, id).catch((error) => {
									return null;
								});
								if (!chat && item) {
									chat = await importChats(localStorage.token, [
										{
											chat: item.chat,
											meta: item?.meta ?? {},
											pinned: false,
											folder_id: null,
											created_at: item?.created_at ?? null,
											updated_at: item?.updated_at ?? null
										}
									]);
								}

								if (chat) {
									if (chat.folder_id) {
										await updateChatFolderIdById(localStorage.token, chat.id, null).catch((error) => {
											toast.error(`${error}`);
											return null;
										});
									}

									if (!chat.pinned) {
										await toggleChatPinnedStatusById(localStorage.token, chat.id);
									}

									initChatList();
								}
							}
						}}
					>
						<div class="pt-1.5 flex flex-col text-gray-900 dark:text-gray-200">
							{#each $pinnedChats as chat, idx (`pinned-chat-${chat?.id ?? idx}`)}
								<ChatItem
									className=""
									id={chat.id}
									title={chat.title}
									createdAt={chat.created_at}
									{shiftKey}
									selected={selectedChatId === chat.id}
									on:select={() => {
										selectedChatId = chat.id;
									}}
									on:unselect={() => {
										selectedChatId = null;
									}}
									on:change={async () => {
										initChatList();
									}}
									on:tag={(e) => {
										const { type, name } = e.detail;
										tagEventHandler(type, name, chat.id);
									}}
								/>
							{/each}
						</div>
					</Folder>
				{/if}

				<Folder
					id="sidebar-chats"
					inlineChevron={true}
					headerHover={false}
					className="px-2 mt-0.5"
					name={$i18n.t('Chats')}
					chevron={true}
					collapsible={true}
					bind:open={showChats}
					on:change={async (e) => {
						selectedFolder.set(null);
					}}
					on:import={(e) => {
						importChatHandler(e.detail);
					}}
					on:drop={async (e) => {
						const { type, id, item } = e.detail;

						if (type === 'chat') {
							let chat = await getChatById(localStorage.token, id).catch((error) => {
								return null;
							});
							if (!chat && item) {
								chat = await importChats(localStorage.token, [
									{
										chat: item.chat,
										meta: item?.meta ?? {},
										pinned: false,
										folder_id: null,
										created_at: item?.created_at ?? null,
										updated_at: item?.updated_at ?? null
									}
								]);
							}

							if (chat) {
								console.log(chat);
								if (chat.folder_id) {
									const res = await updateChatFolderIdById(localStorage.token, chat.id, null).catch(
										(error) => {
											toast.error(`${error}`);
											return null;
										}
									);

									folderRegistry[chat.folder_id]?.setFolderItems();
								}

								if (chat.pinned) {
									const res = await toggleChatPinnedStatusById(localStorage.token, chat.id);
								}

								initChatList();
							}
						} else if (type === 'folder') {
							if (folders[id].parent_id === null) {
								return;
							}

							const res = await updateFolderParentIdById(localStorage.token, id, null).catch(
								(error) => {
									toast.error(`${error}`);
									return null;
								}
							);

							if (res) {
								await initFolders();
							}
						}
					}}
				>
					<svelte:fragment slot="actions"><ChatSortMenu value={chatSort} onChange={changeChatSort} /></svelte:fragment>
					<div class="flex flex-col">
						<div class="pt-1.5">
							{#if $chats}
								{#each sortedChats as chat, idx (`chat-${chat?.id ?? idx}`)}

									<ChatItem
										className=""
										id={chat.id}
										title={chat.title}
										createdAt={chat.created_at}
										{shiftKey}
										selected={selectedChatId === chat.id}
										on:select={() => {
											selectedChatId = chat.id;
										}}
										on:unselect={() => {
											selectedChatId = null;
										}}
										on:change={async () => {
											initChatList();
										}}
										on:tag={(e) => {
											const { type, name } = e.detail;
											tagEventHandler(type, name, chat.id);
										}}
									/>
								{/each}

								{#if $scrollPaginationEnabled && !allChatsLoaded}
									<Loader
										on:visible={(e) => {
											if (!chatListLoading) {
												loadMoreChats();
											}
										}}
									>
										<div class="h-1" aria-hidden="true"></div>
									</Loader>
								{:else}
									<div class="h-1" aria-hidden="true"></div>
								{/if}
							{:else}
								<div class="h-1" aria-hidden="true"></div>
							{/if}
						</div>
					</div>
				</Folder>
				</div>
			</div>
			</div>
			<div class="px-1.5 pt-1.5 pb-2 sticky bottom-0 z-10 sidebar">
				<div class="flex flex-col">
					{#if $user !== undefined && $user !== null}
						<UserMenu
							let:open={userMenuOpen}
							role={$user?.role}
							align="start"
							on:show={(e) => {
							}}
						>
							<div
								class=" flex min-h-11 items-center rounded-md py-2 px-1.5 w-full hover:bg-gray-100 dark:hover:bg-gray-700/50 transition {userMenuOpen ? 'bg-gray-100 dark:bg-gray-700/50' : ''}"
							>
								<div class=" self-center mr-3 relative">
									<img
										src={($user?.profile_image_url ?? '').startsWith('data:')
											? $user?.profile_image_url
											: `${NEVEAI_API_BASE_URL}/users/${$user?.id}/profile/image`}
										class=" size-6.5 object-cover rounded-full"
										alt={$i18n.t('Open User Profile Menu')}
										aria-label={$i18n.t('Open User Profile Menu')}
										on:error={(e) => { (e.currentTarget as HTMLImageElement).src = generateInitialsImage($user?.name ?? '?'); }}
									/>

								</div>
								<div class=" self-center text-[0.8125rem] font-medium truncate max-w-[9rem]">
									{getLimitedUserName($user?.name)}
								</div>
							</div>
						</UserMenu>
					{/if}
				</div>
			</div>
		</div>
	</div>

	{#if !$mobile && $showSidebar}
		<div
			class="relative flex items-center justify-center group border-l border-gray-50 dark:border-gray-850/30 hover:border-gray-200 dark:hover:border-gray-800 transition z-20"
			id="sidebar-resizer"
			on:mousedown={resizeStartHandler}
			role="separator"
		>
			<div
				class=" absolute -left-1.5 -right-1.5 -top-0 -bottom-0 z-20 cursor-col-resize bg-transparent"
			/>
		</div>
	{/if}

<style>
	.sidebar-desktop {
		--sidebar-list-surface: color-mix(in srgb, var(--color-gray-50) 70%, white);
		background-color: var(--sidebar-list-surface);
	}
	:global(.dark) .sidebar-desktop {
		--sidebar-list-surface: color-mix(in srgb, var(--color-gray-850) 80%, var(--color-gray-950));
		background-color: var(--sidebar-list-surface);
	}

	#sidebar { --sidebar-rail: 0.45rem; }
	.sidebar-scroll-fade::-webkit-scrollbar { width: var(--sidebar-rail); }
	#sidebar:not(:hover) .sidebar-scroll-fade::-webkit-scrollbar-thumb {
		visibility: hidden;
		background-color: transparent;
		border-color: transparent;
	}
	@supports not selector(::-webkit-scrollbar) {
		#sidebar:not(:hover) .sidebar-scroll-fade { scrollbar-color: transparent transparent; }
	}
	.sidebar-scroll-fade {
		contain: paint;
		/* Clip glyphs inside the opaque end of the fade. The scroller and
		   its overlay can snap to different physical pixels in WebView2. */
		--content-bottom: calc(100% - min(3px, 0.2rem * var(--fade-bottom, 0)));
		--rail-start: calc(100% - var(--sidebar-rail));
		clip-path: polygon(0 0, 100% 0, 100% 100%, var(--rail-start) 100%,
			var(--rail-start) var(--content-bottom), 0 var(--content-bottom));
	}
	/* Keep fades out of the scroller's paint layer and off its native rail. */
	:global(.dark) .sidebar-list-frame { --sidebar-fade-color: var(--sidebar-list-surface, var(--color-gray-850)); }
	.sidebar-list-frame::before,
	.sidebar-list-frame::after {
		content: '';
		position: absolute;
		inset-inline: 0 var(--sidebar-rail);
		height: 1rem;
		z-index: 1;
		pointer-events: none;
	}
	.sidebar-list-frame::before {
		top: 0;
		opacity: var(--fade-top, 0);
		background: linear-gradient(to bottom, var(--sidebar-fade-color, var(--sidebar-list-surface, var(--color-gray-50))), transparent);
	}
	.sidebar-list-frame::after {
		bottom: 0;
		height: calc(1rem * var(--fade-bottom, 0));
		background: linear-gradient(to top, var(--sidebar-fade-color, var(--sidebar-list-surface, var(--color-gray-50))) min(4px, 25%), transparent);
	}

	@media (max-width: 767px) {
		#sidebar {
			width: min(88vw, 320px);
			max-width: calc(100vw - 2.5rem);
			box-shadow: 16px 0 40px rgb(0 0 0 / 16%);
		}
		#sidebar > div { width: 100%; }
		#sidebar :global(a),
		#sidebar :global(button) { -webkit-tap-highlight-color: transparent; }
		#sidebar-new-chat-button,
		#sidebar-search-button,
		#sidebar :global(a[aria-label='Library']) { min-height: 44px; align-items: center; }
	}
</style>
