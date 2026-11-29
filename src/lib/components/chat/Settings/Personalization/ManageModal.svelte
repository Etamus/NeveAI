<script lang="ts">
	import { toast } from 'svelte-sonner';
	import dayjs from 'dayjs';
	import { getContext, createEventDispatcher, onMount } from 'svelte';
	import { user } from '$lib/stores';
	import { memoryListCache, type SavedMemory } from '$lib/utils/memoryList';

	const dispatch = createEventDispatcher();

	import Modal from '$lib/components/common/Modal.svelte';
	import MobileModalTitle from '$lib/components/common/MobileModalTitle.svelte';
	import AddMemoryModal from './AddMemoryModal.svelte';
	import { deleteMemoriesByUserId, deleteMemoryById } from '$lib/apis/memories';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import EditMemoryModal from './EditMemoryModal.svelte';
	import localizedFormat from 'dayjs/plugin/localizedFormat';
	import ConfirmDialog from '$lib/components/common/ConfirmDialog.svelte';
	import Clear from '$lib/components/icons/Clear.svelte';
	import AddFile from '$lib/components/icons/AddFile.svelte';

	const i18n = getContext('i18n');
	dayjs.extend(localizedFormat);

	export let show = false;
	export let dimBackground = true;

	let memories: SavedMemory[] = [];
	let hasLoaded = false;
	let loadFailed = false;
	let opened = false;
	let loadRequest = 0;

	let showAddMemoryModal = false;
	let showEditMemoryModal = false;

	let selectedMemory = null;

	let showClearConfirmDialog = false;
	let showDeleteConfirmDialog = false;
	let pendingDeleteMemory = null;
	let deleting = false;

	const loadMemories = async (refresh = false) => {
		const requestId = ++loadRequest;
		const owner = $user?.id;
		if (!owner) return;
		loadFailed = false;
		try {
			const result = await memoryListCache.load(owner, localStorage.token, refresh);
			if (requestId === loadRequest && $user?.id === owner) {
				memories = result;
				hasLoaded = true;
			}
		} catch (error) {
			if (requestId === loadRequest) {
				loadFailed = true;
				toast.error(`${error}`);
			}
		}
	};

	export const open = async () => {
		const cached = memoryListCache.read($user?.id ?? '');
		if (cached !== null) {
			memories = cached;
			hasLoaded = true;
			show = true;
			void loadMemories(true);
		} else {
			await loadMemories();
			show = true;
		}
	};
	onMount(() => { void loadMemories(); });
	const onSaved = (event: CustomEvent<SavedMemory>) => {
		loadRequest += 1;
		memories = memoryListCache.save($user?.id ?? '', event.detail);
		hasLoaded = true;
		loadFailed = false;
	};

	const onDeleteConfirmed = async () => {
		if (!pendingDeleteMemory || deleting) return;
		const id = pendingDeleteMemory.id;
		pendingDeleteMemory = null;
		deleting = true;
		try {
			if (await deleteMemoryById(localStorage.token, id)) {
				loadRequest += 1;
				memories = memoryListCache.remove($user?.id ?? '', id);
				toast.success($i18n.t('Memory deleted successfully'));
			}
		} catch (error) {
			toast.error(`${error}`);
		} finally {
			deleting = false;
		}
	};

	let onClearConfirmed = async () => {
		const res = await deleteMemoriesByUserId(localStorage.token).catch((error) => {
			toast.error(`${error}`);
			return null;
		});

		if (res && memories.length > 0) {
			toast.success($i18n.t('Memory cleared successfully'));
			loadRequest += 1;
			memories = memoryListCache.remove($user?.id ?? '');
		}
		showClearConfirmDialog = false;
	};

	$: if (show && !opened) {
		opened = true;
		if (!hasLoaded) void loadMemories();
	} else if (!show) {
		opened = false;
	}
</script>

<Modal mobileFullscreen {dimBackground} size="md" animated={false} initialFocus="[data-memory-manager]" bind:show>
	<div data-memory-manager tabindex="-1" class="flex h-full flex-col outline-none">
		<div class="flex shrink-0 justify-between border-b border-transparent dark:text-gray-300 px-5 pt-4 pb-3">
			<div class=" text-lg font-medium self-center"><MobileModalTitle>{$i18n.t('Memory')}</MobileModalTitle></div>
			<div class="flex items-center gap-1.5">
				<button
					type="button" aria-label={$i18n.t('Limpar')} title={$i18n.t('Limpar')}
					class="grid size-8 place-items-center rounded-lg text-gray-500 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800"
					on:click={() => {
						if (memories.length > 0) {
							showClearConfirmDialog = true;
						} else {
							toast.error($i18n.t('No memories to clear'));
						}
					}}><Clear /></button
				>
				<Tooltip content={$i18n.t('Adicionar')} touch={false} tippyOptions={{ trigger: 'mouseenter' }}>
					<button type="button" aria-label={$i18n.t('Adicionar')} class="grid size-8 place-items-center rounded-lg text-gray-500 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800" on:click={() => { showAddMemoryModal = true; }}><AddFile /></button>
				</Tooltip>
			</div>
		</div>

		<div class="flex min-h-0 flex-1 flex-col w-full md:h-[22rem] md:flex-none px-5 pb-5 dark:text-gray-200">
			<div
				class=" flex flex-col w-full sm:flex-row sm:justify-center sm:space-x-6 min-h-0 flex-1 rounded-xl mb-2 mt-1"
			>
				{#if loadFailed && !hasLoaded}
					<div class="flex h-full w-full items-center justify-center text-sm text-gray-500">{$i18n.t('Failed to load memories')}</div>
				{:else if memories.length > 0}
					<div class="flex min-h-0 flex-1 flex-col text-left text-sm w-full mb-3 overflow-hidden">
						<div data-memory-list-header class="shrink-0 overflow-hidden [scrollbar-gutter:stable]">
							<table class="w-full table-fixed text-sm text-left text-gray-600 dark:text-gray-400">
								<colgroup><col /><col class="hidden md:table-column" style="width: 14rem" /><col style="width: 6rem" /></colgroup>
								<thead
									class="text-xs text-gray-700 bg-transparent dark:text-gray-200 border-b-2 border-gray-50 dark:border-gray-850/30"
								>
									<tr>
										<th scope="col" class="px-3 py-2"> {$i18n.t('Name')} </th>
										<th scope="col" class="px-3 py-2 hidden md:table-cell">
											{$i18n.t('Last Modified')}
										</th>
										<th scope="col" class="px-3 py-2 text-right" />
									</tr>
								</thead>
							</table>
						</div>
						<div data-memory-list-body class="min-h-0 flex-1 overflow-y-auto overscroll-contain [scrollbar-gutter:stable]">
							<table class="w-full table-fixed text-sm text-left text-gray-600 dark:text-gray-400">
								<colgroup><col /><col class="hidden md:table-column" style="width: 14rem" /><col style="width: 6rem" /></colgroup>
								<tbody>
									{#each memories as memory}
										<tr class="border-b border-gray-50 dark:border-gray-850/30 items-center">
											<td class="px-3 py-1">
												<div class="line-clamp-1">
													{memory.content}
												</div>
											</td>
											<td class="px-3 py-1 hidden md:table-cell h-[2.5rem]">
												<div class="my-auto truncate whitespace-nowrap" title={dayjs(memory.updated_at * 1000).format('LLL')}>
													{dayjs(memory.updated_at * 1000).format('LLL')}
												</div>
											</td>
											<td class="px-3 py-1">
												<div class="flex justify-end w-full">
													<Tooltip content="Editar">
														<button
															aria-label={$i18n.t('Edit')}
															class="self-center w-fit text-sm px-2 py-2 hover:bg-black/5 dark:hover:bg-white/5 rounded-xl"
															on:click={() => {
																selectedMemory = memory;
																showEditMemoryModal = true;
															}}
														>
															<svg
																xmlns="http://www.w3.org/2000/svg"
																fill="none"
																viewBox="0 0 24 24"
																stroke-width="2"
																stroke="currentColor"
																aria-hidden="true"
																class="w-4 h-4"
																><path
																	stroke-linecap="round"
																	stroke-linejoin="round"
																	d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"
																/><path
																	stroke-linecap="round"
																	stroke-linejoin="round"
																	d="m15 5 4 4"
																/></svg
															>
														</button>
													</Tooltip>

													<Tooltip content={$i18n.t('Delete')}>
														<button
															aria-label={$i18n.t('Delete')}
															disabled={deleting}
															class="self-center w-fit text-sm px-2 py-2 hover:bg-black/5 dark:hover:bg-white/5 rounded-xl"
															on:click={() => {
																pendingDeleteMemory = memory;
																showDeleteConfirmDialog = true;
															}}
														>
															<svg
																xmlns="http://www.w3.org/2000/svg"
																fill="none"
																viewBox="0 0 24 24"
																stroke-width="1.5"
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
												</div>
											</td>
										</tr>
									{/each}
								</tbody>
							</table>
						</div>
					</div>
				{:else if hasLoaded}
					<div class="text-center flex h-full text-sm w-full">
						<div class=" my-auto pb-10 px-4 w-full text-gray-500">
							{$i18n.t('Memories accessible by LLMs will be shown here.')}
						</div>
					</div>
				{/if}
			</div>
		</div>
	</div>
</Modal>

<ConfirmDialog
	title={$i18n.t('Delete memory')}
	message={$i18n.t('Are you sure you want to delete this memory? This action cannot be undone.')}
	confirmLabel={$i18n.t('Delete')}
	bind:show={showDeleteConfirmDialog}
	animated={false}
	on:confirm={onDeleteConfirmed}
	on:cancel={() => { pendingDeleteMemory = null; }}
/>

<ConfirmDialog
	title={$i18n.t('Limpar memória')}
	message={$i18n.t('Are you sure you want to clear all memories? This action cannot be undone.')}
	bind:show={showClearConfirmDialog}
	animated={false}
	on:confirm={onClearConfirmed}
	on:cancel={() => {
		showClearConfirmDialog = false;
	}}
/>

<AddMemoryModal
	bind:show={showAddMemoryModal}
	on:save={onSaved}
/>

<EditMemoryModal
	bind:show={showEditMemoryModal}
	memory={selectedMemory}
	on:save={onSaved}
/>
