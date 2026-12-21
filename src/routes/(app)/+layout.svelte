<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { onMount, onDestroy, tick, getContext } from 'svelte';
	import { openDB, deleteDB } from 'idb';
	import fileSaver from 'file-saver';
	const { saveAs } = fileSaver;

	import { goto } from '$app/navigation';
	import { page } from '$app/stores';

	import { getModels, getToolServersData, getVersionUpdates } from '$lib/apis';
	import { getTools } from '$lib/apis/tools';
	import { getBanners } from '$lib/apis/configs';
	import { getTerminalServers } from '$lib/apis/terminal';
	import { getUserSettings } from '$lib/apis/users';
	import { normalizeModelFavorites } from '$lib/utils/modelFavorites';
	import { animateSidebarPane } from '$lib/utils/animateSidebarPane';
	import { saveModelFavorites } from '$lib/utils/modelFavoriteActions';

	import { NEVEAI_VERSION, NEVEAI_API_BASE_URL } from '$lib/constants';
	import { getAvailableUpdateTargets } from '$lib/utils/updateAvailability';
	import { createUpdateToastManager } from '$lib/utils/updateToast';

	import { config, user, settings, models, tools, banners, showSettings, showSettingsTab, temporaryChatEnabled, toolServers, terminalServers, showSearch, showSidebar, sidebarWidth, showControls, mobile, neveDownloadToast, loadShortCodesToEmojis } from '$lib/stores';

	import Sidebar from '$lib/components/layout/Sidebar.svelte';
	import SettingsModal from '$lib/components/chat/SettingsModal.svelte';
	import ModelsModal from '$lib/components/chat/ModelsModal.svelte';
	import NeveUpdateToast from '$lib/components/chat/NeveUpdateToast.svelte';
	import { toastCategoryEnabled } from '$lib/utils/toastPreferences';
	import DownloadProgressToast from '$lib/components/chat/DownloadNeveModelsProgressToast.svelte';
	import LocalModelRuntimeToast from '$lib/components/chat/LocalModelRuntimeToast.svelte';
	import {
		LOCAL_MODEL_RUNTIME_EVENT,
		MODEL_SWITCH_BUSY,
		type LocalModelRuntimeEventDetail
	} from '$lib/apis/llamacpp';
	import Modal from '$lib/components/common/Modal.svelte';
	import Spinner from '$lib/components/common/Spinner.svelte';
	import { Shortcut, shortcuts } from '$lib/shortcuts';

	const i18n = getContext('i18n');

	let loaded = false;
	let DB = null;
	let localDBChats = [];

	let updateCheckInterval: ReturnType<typeof setInterval>;
	const updateToastManager = createUpdateToastManager();
	let updateToastShownVersion = '';
	let updateNotes = '';
	let updateToastHeight = 0;
	let downloadToastHeight = 0;
	let modelRuntimeToastHeight = 0;
	let modelRuntimeToast: LocalModelRuntimeEventDetail | null = null;
	let modelRuntimeToastTimer: ReturnType<typeof setTimeout> | undefined;
	let updateToastObserver: MutationObserver | undefined;
	let unsubscribeUpdateRoute: (() => void) | undefined;
	let unsubscribeUpdateSettings: (() => void) | undefined;
	let unsubscribeUpdatePreferences: (() => void) | undefined;

	const hasVisibleModal = () =>
		Array.from(document.querySelectorAll<HTMLElement>('.modal, [role="dialog"][aria-modal="true"]'))
			.some((element) =>
				!element.closest('[data-sonner-toast]') &&
				element.getAttribute('aria-hidden') !== 'true' &&
				!element.classList.contains('hidden') &&
				(element.offsetParent !== null || element.getClientRects().length > 0)
			);

	const syncUpdateToast = () => {
		const pathname = $page.url.pathname;
		const isChat = pathname === '/' || /^\/c\/[^/]+\/?$/.test(pathname);
		updateToastShownVersion = updateToastManager.visibleVersion(
			isChat && !$showSettings && !hasVisibleModal()
		);
	};

	$: if (typeof document !== 'undefined') {
		document.documentElement.style.setProperty(
			'--neve-update-toast-offset',
			updateToastShownVersion ? `${Math.max(updateToastHeight, 68) + 14}px` : '0px'
		);
	}

	$: if (typeof document !== 'undefined') {
		document.documentElement.style.setProperty(
			'--neve-download-toast-offset',
			$neveDownloadToast && toastCategoryEnabled($settings, 'downloads') ? `${Math.max(downloadToastHeight, 82) + 14}px` : '0px'
		);
	}

	$: if (typeof document !== 'undefined') {
		document.documentElement.style.setProperty(
			'--neve-model-runtime-toast-offset',
			modelRuntimeToast && toastCategoryEnabled($settings, 'runtime') ? `${Math.max(modelRuntimeToastHeight, 68) + 14}px` : '0px'
		);
	}

	const modelRuntimeName = (detail: LocalModelRuntimeEventDetail) => {
		if (detail.displayName?.trim()) return detail.displayName.trim();
		const filename = String(detail.filename || detail.result?.filename || '').trim();
		const modelId = String(detail.modelId || detail.result?.id || '').trim();
		const model = ($models ?? []).find((item) =>
			item.id === modelId ||
			item.id === `local/${filename}` ||
			item.name === filename ||
			item.info?.meta?.filename === filename
		);
		const fallback = filename || modelId.replace(/^local\//, '') || 'Modelo local';
		return model?.name || fallback.replace(/\.gguf$/i, '');
	};

	const handleModelRuntime = (event: Event) => {
		const detail = (event as CustomEvent<LocalModelRuntimeEventDetail>).detail;
		if (!detail) return;
		clearTimeout(modelRuntimeToastTimer);
		if (detail.phase === 'error' && detail.error === MODEL_SWITCH_BUSY) {
			modelRuntimeToast = null;
			toast.error($i18n.t(MODEL_SWITCH_BUSY));
			return;
		}
		modelRuntimeToast = detail;
		if (detail.phase !== 'start') {
			modelRuntimeToastTimer = setTimeout(
				() => (modelRuntimeToast = null),
				detail.phase === 'error' ? 4500 : 2200
			);
		}
	};

	onMount(() => {
		window.addEventListener(LOCAL_MODEL_RUNTIME_EVENT, handleModelRuntime);
		return () => window.removeEventListener(LOCAL_MODEL_RUNTIME_EVENT, handleModelRuntime);
	});

	const closeUpdateToast = () => {
		updateToastManager.dismiss();
		updateToastShownVersion = '';
	};

	const openUpdateSettings = async () => {
		closeUpdateToast();
		showSettingsTab.set('updates');
		await tick();
		showSettings.set(true);
	};

	const clearChatInputStorage = () => {
		const chatInputKeys = Object.keys(localStorage).filter((key) => key.startsWith('chat-input'));
		if (chatInputKeys.length > 0) {
			chatInputKeys.forEach((key) => {
				localStorage.removeItem(key);
			});
		}
	};

	const checkLocalDBChats = async () => {
		try {
			// Check if IndexedDB exists
			DB = await openDB('Chats', 1);

			if (!DB) {
				return;
			}

			const chats = await DB.getAllFromIndex('chats', 'timestamp');
			localDBChats = chats.map((item, idx) => chats[chats.length - 1 - idx]);

			if (localDBChats.length === 0) {
				await deleteDB('Chats');
			}
		} catch (error) {
			// IndexedDB Not Found
		}
	};

	const setUserSettings = async (cb: () => Promise<void>) => {
		let userSettings = await getUserSettings(localStorage.token).catch((error) => {
			console.error(error);
			return null;
		});

		if (!userSettings) {
			try {
				userSettings = JSON.parse(localStorage.getItem('settings') ?? '{}');
			} catch (e: unknown) {
				console.error('Failed to parse settings from localStorage', e);
				userSettings = {};
			}
		}

		if (userSettings?.ui) {
			settings.set(normalizeModelFavorites(userSettings.ui));
			if ('pinnedModels' in userSettings.ui) {
				void saveModelFavorites().catch((error) => console.error('Failed to migrate model favorites', error));
			}
		}

		if (cb) {
			await cb();
		}
	};

	const setModels = async () => {
		models.set(
			await getModels(
				localStorage.token,
				$config?.features?.enable_direct_connections ? ($settings?.directConnections ?? null) : null
			)
		);
	};

	const setToolServers = async () => {
		let toolServersData = await getToolServersData($settings?.toolServers ?? []);
		toolServersData = toolServersData.filter((data) => {
			if (!data || data.error) {
				toast.error(
					$i18n.t(`Failed to connect to {{URL}} OpenAPI tool server`, {
						URL: data?.url
					})
				);
				return false;
			}
			return true;
		});
		toolServers.set(toolServersData);

		// Inject enabled terminal servers as always-on tool servers
		const enabledTerminals = ($settings?.terminalServers ?? []).filter((s) => s.enabled);
		if (enabledTerminals.length > 0) {
			let terminalServersData = await getToolServersData(
				enabledTerminals.map((t) => ({
					url: t.url,
					auth_type: t.auth_type ?? 'bearer',
					key: t.key ?? '',
					path: t.path ?? '/openapi.json',
					config: { enable: true }
				}))
			);
			terminalServersData = terminalServersData
				.filter((data) => {
					if (!data || data.error) {
						toast.error(
							$i18n.t(`Failed to connect to {{URL}} terminal server`, {
								URL: data?.url
							})
						);
						return false;
					}
					return true;
				})
				.map((data, i) => ({
					...data,
					key: enabledTerminals[i]?.key ?? ''
				}));

			terminalServers.set(terminalServersData);
		} else {
			terminalServers.set([]);
		}

		// Fetch terminal servers the user has access to (for FileNav + terminal_id)
		const systemTerminals = await getTerminalServers(localStorage.token);
		if (systemTerminals.length > 0) {
			// Store with proxy URL and session key for FileNav file browsing
			const terminalEntries = systemTerminals.map((t) => ({
				id: t.id,
				url: `${NEVEAI_API_BASE_URL}/terminals/${t.id}`,
				name: t.name,
				key: localStorage.token
			}));
			terminalServers.update((existing) => [...existing, ...terminalEntries]);
		}
	};

	const setBanners = async () => {
		const bannersData = await getBanners(localStorage.token);
		banners.set(bannersData);
	};

	const setTools = async () => {
		const toolsData = await getTools(localStorage.token);
		tools.set(toolsData);
	};

	onMount(async () => {
		if ($user === undefined || $user === null) {
			await goto('/');
			return;
		}
		if (!['user', 'admin'].includes($user?.role)) {
			return;
		}

		clearChatInputStorage();
		try {
		await Promise.all([
			checkLocalDBChats(),
			setBanners().catch((e) => console.error('Failed to load banners:', e)),
			setTools().catch((e) => console.error('Failed to load tools:', e)),
			setUserSettings(async () => {
				await Promise.all([
					setModels().catch((e) => console.error('Failed to load models:', e)),
					setToolServers().catch((e) => console.error('Failed to load tool servers:', e))
				]);
			}).catch((e) => console.error('Failed to load user settings:', e))
		]);
		} catch(e) {
			console.error('Promise.all failed:', e);
		}

		// Load emoji shortcodes in background (not blocking)
		loadShortCodesToEmojis();

		// Helper function to check if the pressed keys match the shortcut definition
		const isShortcutMatch = (event: KeyboardEvent, shortcut): boolean => {
			const keys = shortcut?.keys || [];

			const normalized = keys.map((k) => k.toLowerCase());
			const needCtrl = normalized.includes('ctrl') || normalized.includes('mod');
			const needShift = normalized.includes('shift');
			const needAlt = normalized.includes('alt');

			const mainKeys = normalized.filter((k) => !['ctrl', 'shift', 'alt', 'mod'].includes(k));

			// Get the main key pressed
			const keyPressed = event.key.toLowerCase();

			// Check modifiers
			if (needShift && !event.shiftKey) return false;

			if (needCtrl && !(event.ctrlKey || event.metaKey)) return false;
			if (!needCtrl && (event.ctrlKey || event.metaKey)) return false;
			if (needAlt && !event.altKey) return false;
			if (!needAlt && event.altKey) return false;

			if (mainKeys.length && !mainKeys.includes(keyPressed)) return false;

			return true;
		};

		const setupKeyboardShortcuts = () => {
			document.addEventListener('keydown', async (event) => {
				if (isShortcutMatch(event, shortcuts[Shortcut.SEARCH])) {
					console.log('Shortcut triggered: SEARCH');
					event.preventDefault();
					showSearch.set(!$showSearch);
				} else if (isShortcutMatch(event, shortcuts[Shortcut.NEW_CHAT])) {
					console.log('Shortcut triggered: NEW_CHAT');
					event.preventDefault();
					document.getElementById('sidebar-new-chat-button')?.click();
				} else if (isShortcutMatch(event, shortcuts[Shortcut.FOCUS_INPUT])) {
					console.log('Shortcut triggered: FOCUS_INPUT');
					event.preventDefault();
					document.getElementById('chat-input')?.focus();
				} else if (isShortcutMatch(event, shortcuts[Shortcut.COPY_LAST_CODE_BLOCK])) {
					console.log('Shortcut triggered: COPY_LAST_CODE_BLOCK');
					event.preventDefault();
					([...document.getElementsByClassName('copy-code-button')]?.at(-1) as HTMLElement)?.click();
				} else if (isShortcutMatch(event, shortcuts[Shortcut.COPY_LAST_RESPONSE])) {
					console.log('Shortcut triggered: COPY_LAST_RESPONSE');
					event.preventDefault();
					([...document.getElementsByClassName('copy-response-button')]?.at(-1) as HTMLElement)?.click();
				} else if (isShortcutMatch(event, shortcuts[Shortcut.TOGGLE_SIDEBAR])) {
					console.log('Shortcut triggered: TOGGLE_SIDEBAR');
					event.preventDefault();
					showSidebar.set(!$showSidebar);
				} else if (isShortcutMatch(event, shortcuts[Shortcut.DELETE_CHAT])) {
					console.log('Shortcut triggered: DELETE_CHAT');
					event.preventDefault();
					document.getElementById('delete-chat-button')?.click();
				} else if (isShortcutMatch(event, shortcuts[Shortcut.OPEN_SETTINGS])) {
					console.log('Shortcut triggered: OPEN_SETTINGS');
					event.preventDefault();
					showSettings.set(!$showSettings);
				} else if (isShortcutMatch(event, shortcuts[Shortcut.CLOSE_MODAL])) {
					console.log('Shortcut triggered: CLOSE_MODAL');
					event.preventDefault();
					showSettings.set(false);
				} else if (isShortcutMatch(event, shortcuts[Shortcut.OPEN_MODEL_SELECTOR])) {
					console.log('Shortcut triggered: OPEN_MODEL_SELECTOR');
					event.preventDefault();
					document.getElementById('model-selector-0-button')?.click();
				} else if (isShortcutMatch(event, shortcuts[Shortcut.NEW_TEMPORARY_CHAT])) {
					console.log('Shortcut triggered: NEW_TEMPORARY_CHAT');
					event.preventDefault();
					if ($user?.role !== 'admin' && $user?.permissions?.chat?.temporary_enforced) {
						temporaryChatEnabled.set(true);
					} else {
						temporaryChatEnabled.set(!$temporaryChatEnabled);
					}
					await goto('/');
					setTimeout(() => {
						document.getElementById('new-chat-button')?.click();
					}, 0);
				} else if (isShortcutMatch(event, shortcuts[Shortcut.GENERATE_MESSAGE_PAIR])) {
					console.log('Shortcut triggered: GENERATE_MESSAGE_PAIR');
					event.preventDefault();
					document.getElementById('generate-message-pair-button')?.click();
				} else if (
					isShortcutMatch(event, shortcuts[Shortcut.REGENERATE_RESPONSE]) &&
					document.activeElement?.id === 'chat-input'
				) {
					console.log('Shortcut triggered: REGENERATE_RESPONSE');
					event.preventDefault();
					([...document.getElementsByClassName('regenerate-response-button')]?.at(-1) as HTMLElement)?.click();
				}
			});
		};
		setupKeyboardShortcuts();

		if ($user?.role === 'admin' || ($user?.permissions?.chat?.temporary ?? true)) {
			if ($page.url.searchParams.get('temporary-chat') === 'true') {
				temporaryChatEnabled.set(true);
			}

			if ($user?.role !== 'admin' && $user?.permissions?.chat?.temporary_enforced) {
				temporaryChatEnabled.set(true);
			}
		}

		if ($user?.role === 'admin' && $config?.features?.enable_version_update_check) {
			localStorage.removeItem('neveai.dismissedUpdateVersion');
			unsubscribeUpdateRoute = page.subscribe(syncUpdateToast);
			unsubscribeUpdateSettings = showSettings.subscribe(syncUpdateToast);
			unsubscribeUpdatePreferences = settings.subscribe((value) => {
				updateToastManager.setSettings(value);
				syncUpdateToast();
			});
			updateToastObserver = new MutationObserver(syncUpdateToast);
			updateToastObserver.observe(document.body, {
				childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'aria-hidden']
			});
			checkForVersionUpdates();
			updateCheckInterval = setInterval(checkForVersionUpdates, 10 * 60 * 1000);
		}
		// Persist showControls: track open/close state separately from saved size
		// chatControlsSize always retains the last width for openPane()
		await showControls.set(!$mobile ? localStorage.showControls === 'true' : false);
		showControls.subscribe((value) => {
			localStorage.showControls = value ? 'true' : 'false';
		});

		await tick();

		loaded = true;
	});

	const checkForVersionUpdates = async () => {
		const version = await getVersionUpdates(localStorage.token).catch(() => null);
		if (!version) return;
		const targets = getAvailableUpdateTargets(version, NEVEAI_VERSION);
		updateNotes = (targets[0]?.startsWith('NeveAI ') ? version : version?.llama_cpp)?.release_notes ?? '';
		updateToastManager.setVersion(targets.join(' • '));
		syncUpdateToast();
	};

	onDestroy(() => {
		clearInterval(updateCheckInterval);
		updateToastObserver?.disconnect();
		unsubscribeUpdateRoute?.();
		unsubscribeUpdateSettings?.();
		unsubscribeUpdatePreferences?.();
		if (typeof document !== 'undefined') {
			document.documentElement.style.removeProperty('--neve-update-toast-offset');
			document.documentElement.style.removeProperty('--neve-download-toast-offset');
			document.documentElement.style.removeProperty('--neve-model-runtime-toast-offset');
		}
		clearTimeout(modelRuntimeToastTimer);
	});
</script>

<SettingsModal bind:show={$showSettings} />
{#if $user?.role === 'admin'}
	<ModelsModal />
{/if}

{#if updateToastShownVersion}
	<div data-neve-toast data-neve-toast-kind="update" role="status" aria-live="polite" class="fixed right-[9px] top-7 z-[1000000000] max-[600px]:left-[19px] max-[600px]:right-auto max-[600px]:top-4" bind:clientHeight={updateToastHeight}>
		<NeveUpdateToast version={updateToastShownVersion} notes={updateNotes} onClose={closeUpdateToast} onOpen={openUpdateSettings} />
	</div>
{/if}

{#if $neveDownloadToast && toastCategoryEnabled($settings, 'downloads')}
	<div
		data-neve-toast
		data-neve-toast-kind="download"
		role="status"
		aria-live="polite"
		class="fixed right-[9px] top-[calc(1.75rem+var(--neve-update-toast-offset,0px))] z-[1000000000] max-[600px]:left-[19px] max-[600px]:right-auto max-[600px]:top-[calc(1rem+var(--neve-update-toast-offset,0px))]"
		bind:clientHeight={downloadToastHeight}
	>
		<DownloadProgressToast
			name={$neveDownloadToast.name}
			progress={$neveDownloadToast.progress}
			label={$neveDownloadToast.label}
			cancelling={$neveDownloadToast.cancelling}
			paused={$neveDownloadToast.paused}
			onCancel={$neveDownloadToast.onCancel}
			onPause={$neveDownloadToast.onPause}
		/>
	</div>
{/if}

{#if modelRuntimeToast && toastCategoryEnabled($settings, 'runtime')}
	<div
		data-neve-toast
		data-neve-toast-kind="runtime"
		role="status"
		aria-live="polite"
		class="fixed right-[9px] top-[calc(1.75rem+var(--neve-update-toast-offset,0px)+var(--neve-download-toast-offset,0px))] z-[1000000000] max-[600px]:left-[19px] max-[600px]:right-auto max-[600px]:top-[calc(1rem+var(--neve-update-toast-offset,0px)+var(--neve-download-toast-offset,0px))]"
		bind:clientHeight={modelRuntimeToastHeight}
	>
		<LocalModelRuntimeToast
			name={modelRuntimeName(modelRuntimeToast)}
			action={modelRuntimeToast.action}
			phase={modelRuntimeToast.phase}
			error={modelRuntimeToast.error || ''}
		/>
	</div>
{/if}



{#if $user}
	<div class="app relative">
		<div
			style:--sidebar-width={`${$sidebarWidth}px`}
			class=" text-gray-700 dark:text-gray-100 bg-white dark:bg-gray-950 h-screen max-h-[100dvh] overflow-auto flex flex-row"
		>
			{#if localDBChats.length > 0}
					<div class="fixed w-full h-full flex z-50">
						<div
							class="absolute w-full h-full backdrop-blur-md bg-white/20 dark:bg-gray-900/50 flex justify-center"
						>
							<div class="m-auto pb-44 flex flex-col justify-center">
								<div class="max-w-md">
									<div class="text-center dark:text-white text-2xl font-medium z-50">
										{$i18n.t('Important Update')}<br />
										{$i18n.t('Action Required for Chat Log Storage')}
									</div>

									<div class=" mt-4 text-center text-sm dark:text-gray-200 w-full">
										{$i18n.t(
											"Saving chat logs directly to your browser's storage is no longer supported. Please take a moment to download and delete your chat logs by clicking the button below. Don't worry, you can easily re-import your chat logs to the backend through"
										)}
										<span class="font-medium dark:text-white"
											>{$i18n.t('Settings')} > {$i18n.t('Chats')} > {$i18n.t('Import Chats')}</span
										>. {$i18n.t(
											'This ensures that your valuable conversations are securely saved to your backend database. Thank you!'
										)}
									</div>

									<div class=" mt-6 mx-auto relative group w-fit">
										<button
											class="relative z-20 flex px-5 py-2 rounded-full bg-white border border-gray-100 dark:border-none hover:bg-gray-100 transition font-medium text-sm"
											on:click={async () => {
												let blob = new Blob([JSON.stringify(localDBChats)], {
													type: 'application/json'
												});
												saveAs(blob, `chat-export-${Date.now()}.json`);

												const tx = DB.transaction('chats', 'readwrite');
												await Promise.all([tx.store.clear(), tx.done]);
												await deleteDB('Chats');

												localDBChats = [];
											}}
										>
											{$i18n.t('Download & Delete')}
										</button>

										<button
											class="text-xs text-center w-full mt-2 text-gray-400 underline"
											on:click={async () => {
												localDBChats = [];
											}}>{$i18n.t('Close')}</button
										>
									</div>
								</div>
							</div>
						</div>
					</div>
			{/if}

			<Sidebar />

			{#if loaded}
					<div
						class="h-full min-w-0 overflow-hidden"
						data-sidebar-pane
						use:animateSidebarPane={$showSidebar && !$mobile}
					>
						<slot />
					</div>
				{:else}
					<div
						class="h-full min-w-0 flex items-center justify-center"
						data-sidebar-pane
						use:animateSidebarPane={$showSidebar && !$mobile}
					>
						<Spinner className="size-5" />
					</div>
			{/if}
		</div>
	</div>
{/if}

<style>


	@keyframes l {
		to {
			clip-path: inset(0 -1ch 0 0);
		}
	}






</style>
