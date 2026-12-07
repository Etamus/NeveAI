<script lang="ts">
	import { getContext, onMount, tick } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { config, models, settings, user, showSettingsTab, mobile } from '$lib/stores';
	import { updateUserSettings } from '$lib/apis/users';
	import { memoryListCache } from '$lib/utils/memoryList';
	import { getModels as _getModels } from '$lib/apis';

	import Modal from '../common/Modal.svelte';
	import MobileModalTitle from '../common/MobileModalTitle.svelte';
	import General from './Settings/General.svelte';
	import DataControls from './Settings/DataControls.svelte';
	import Personalization from './Settings/Personalization.svelte';
	import About from './Settings/About.svelte';
	import Notifications from './Settings/Notifications.svelte';
	import Updates from './Settings/Updates.svelte';
	import Bell from '../icons/Bell.svelte';
	import UpdateClock from '../icons/UpdateClock.svelte';
	import Search from '../icons/Search.svelte';
	import XMark from '../icons/XMark.svelte';
	import DatabaseSettings from '../icons/DatabaseSettings.svelte';
	import SettingsAlt from '../icons/SettingsAlt.svelte';
	import UserCircle from '../icons/UserCircle.svelte';
	import Face from '../icons/Face.svelte';
	import UserBadgeCheck from '../icons/UserBadgeCheck.svelte';
	import Info from '../icons/Info.svelte';
	import ChevronRight from '../icons/ChevronRight.svelte';

	import type { I18nStore } from '$lib/i18n';
	const i18n = getContext<I18nStore>('i18n');

	export let show = false;
	$: if (show && $user?.id && $config?.features?.enable_memories) {
		void memoryListCache.load($user.id, localStorage.token).catch(() => {});
	}
	let wasShown = false;
	let mobileSettingsPage = false;
	const selectTab = (tab: string) => {
		selectedTab = tab;
		if ($mobile) mobileSettingsPage = true;
	};

	$: if (show) {
		if (!wasShown) { wasShown = true; mobileSettingsPage = $mobile && Boolean($showSettingsTab); }
		addScrollListener();
		if ($showSettingsTab) {
			selectedTab = $showSettingsTab;
			if ($mobile) mobileSettingsPage = true;
			showSettingsTab.set('');
		}
	} else {
		wasShown = false;
		selectedTab = $showSettingsTab || 'general';
		mobileSettingsPage = $mobile && Boolean($showSettingsTab);
		search = '';
		setFilteredSettings();
		removeScrollListener();
	}

	interface SettingsTab {
		id: string;
		title: string;
		keywords: string[];
	}

	const allSettings: SettingsTab[] = [
		{
			id: 'general',
			title: 'General',
			keywords: [
				'advancedparams',
				'advancedparameters',
				'advanced params',
				'advanced parameters',
				'configuration',
				'defaultparameters',
				'default parameters',
				'defaultsettings',
				'default settings',
				'general',
				'keepalive',
				'keep alive',
				'languages',
				'notifications',
				'requestmode',
				'request mode',
				'systemparameters',
				'system parameters',
				'systemprompt',
				'system prompt',
				'systemsettings',
				'system settings',
				'theme',
				'translate',
				'neveaisettings',
				'neveai settings'
			]
		},
		{ id: 'notifications', title: 'Notifications', keywords: ['notificações', 'notificacoes', 'toasts', 'avisos'] },
		{
			id: 'personalization',
			title: 'Personalization',
			keywords: [
				'account preferences',
				'account settings',
				'accountpreferences',
				'accountsettings',
				'custom settings',
				'customsettings',
				'experimental',
				'memories',
				'memory',
				'personalization',
				'personalize',
				'personal settings',
				'personalsettings',
				'profile',
				'user preferences',
				'userpreferences'
			]
		},
		{
			id: 'data_controls',
			title: 'Data Controls',
			keywords: [
				'archive all chats',
				'archive chats',
				'archiveallchats',
				'archivechats',
				'archived chats',
				'archivedchats',
				'chat activity',
				'chat history',
				'chat settings',
				'chatactivity',
				'chathistory',
				'chatsettings',
				'conversation activity',
				'conversation history',
				'conversationactivity',
				'conversationhistory',
				'conversations',
				'convos',
				'delete all chats',
				'delete chats',
				'deleteallchats',
				'deletechats',
				'export chats',
				'exportchats',
				'import chats',
				'importchats',
				'message activity',
				'message archive',
				'message history',
				'messagearchive',
				'messagehistory'
			]
		},
		{ id: 'updates', title: 'Updates', keywords: ['atualizações', 'atualizacoes', 'llama.cpp', 'neveai'] },
		{
			id: 'about',
			title: 'Sobre',
			keywords: [
				'about',
				'sobre',
				'version',
				'versao',
				'versão',
				'creator',
				'criador',
				'mateus',
				'etamus',
				'github',
				'hugging face',
				'license',
				'licenca',
				'licença'
			]
		}
	];

	let availableSettings = [];
	let filteredSettings = [];

	let search = '';
	let searchDebounceTimeout;

	const getAvailableSettings = () => {
		return allSettings.filter((tab) => {
			if (tab.id === 'updates') return $user?.role === 'admin';
			if (tab.id === 'personalization') {
				return true;
			}

			// Admin-only tabs
			if (tab.id.startsWith('admin-')) {
				return $user?.role === 'admin';
			}

			return true;
		});
	};

	const setFilteredSettings = () => {
		filteredSettings = availableSettings
			.filter((tab) => {
				return (
					search === '' ||
					tab.title.toLowerCase().includes(search.toLowerCase().trim()) ||
					tab.keywords.some((keyword) => keyword.includes(search.toLowerCase().trim()))
				);
			})
			.map((tab) => tab.id);

		if (filteredSettings.length > 0 && !filteredSettings.includes(selectedTab)) {
			selectedTab = filteredSettings[0];
		}
	};

	const searchDebounceHandler = () => {
		if (searchDebounceTimeout) {
			clearTimeout(searchDebounceTimeout);
		}

		searchDebounceTimeout = setTimeout(() => {
			setFilteredSettings();
		}, 100);
	};

	const saveSettings = async (updated) => {
		console.log(updated);
		await settings.set({ ...$settings, ...updated });
		await models.set(await getModels());
		await updateUserSettings(localStorage.token, { ui: $settings });
	};

	const getModels = async () => {
		return await _getModels(localStorage.token);
	};

	let selectedTab = 'general';
	let updateJob = { status: 'idle' };

	// Function to handle sideways scrolling
	const scrollHandler = (event) => {
		if ($mobile) return;
		const settingsTabsContainer = document.getElementById('settings-tabs-container');
		if (settingsTabsContainer) {
			event.preventDefault(); // Prevent default vertical scrolling
			settingsTabsContainer.scrollLeft += event.deltaY; // Scroll sideways
		}
	};

	const addScrollListener = async () => {
		await tick();
		const settingsTabsContainer = document.getElementById('settings-tabs-container');
		if (settingsTabsContainer) {
			settingsTabsContainer.addEventListener('wheel', scrollHandler);
		}
	};

	const removeScrollListener = async () => {
		await tick();
		const settingsTabsContainer = document.getElementById('settings-tabs-container');
		if (settingsTabsContainer) {
			settingsTabsContainer.removeEventListener('wheel', scrollHandler);
		}
	};

	onMount(() => {
		availableSettings = getAvailableSettings();
		setFilteredSettings();

		config.subscribe((configData) => {
			availableSettings = getAvailableSettings();
			setFilteredSettings();
		});
	});
</script>

<Modal size="md" bind:show keepMounted mobileFullscreen mobileStep={mobileSettingsPage ? selectedTab : ''} onMobileStepBack={() => mobileSettingsPage = false}>
	<div class="settings-shell text-gray-700 dark:text-gray-100" class:mobile-settings-detail={mobileSettingsPage}>
		<div class="flex justify-between items-center px-5 pt-4 pb-3">
			<div class="flex min-w-0 items-center gap-2 text-lg font-semibold dark:text-gray-100">
				<MobileModalTitle>{$mobile && mobileSettingsPage ? $i18n.t(selectedTab === 'about' ? 'About' : allSettings.find(tab => tab.id === selectedTab)?.title ?? 'Settings') : $i18n.t('Settings')}</MobileModalTitle>
			</div>
			<button data-mobile-modal-close
				aria-label={$i18n.t('Close settings modal')}
				class="settings-close text-gray-400 hover:text-gray-600 dark:hover:text-gray-200 transition"
				on:click={() => {
					show = false;
				}}
			>
				<XMark className="w-5 h-5"></XMark>
			</button>
		</div>

		<div class="settings-body flex min-w-0 flex-col md:flex-row w-full">
			<div
				role="tablist"
				id="settings-tabs-container"
				class="tabs relative flex min-w-0 shrink-0 flex-row overflow-x-auto gap-1 px-3 py-3 md:px-3 md:gap-0.5 md:flex-col md:flex-none md:w-44 md:min-h-[22rem] md:max-h-[22rem] dark:text-gray-200 text-sm text-left md:after:absolute md:after:inset-y-3 md:after:end-0 md:after:border-e md:after:border-gray-200/30 dark:md:after:border-gray-700/20 md:after:pointer-events-none"
			>

				{#if filteredSettings.length > 0}
					{#each filteredSettings as tabId (tabId)}
						{#if tabId === 'general'}
							<button
								role="tab"
								aria-controls="tab-general"
								aria-selected={selectedTab === 'general'}
								class="px-3 py-2 min-w-fit rounded-lg flex items-center gap-2 transition
								{selectedTab === 'general'
									? 'font-semibold text-gray-900 dark:text-white bg-gray-100 dark:bg-gray-800'
									: 'text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800/50'}"
								on:click={() => {
									selectTab('general');
								}}
							>
								<SettingsAlt strokeWidth="2" />
								<span>{$i18n.t('General')}</span>
								<span class="mobile-settings-chevron hidden"><ChevronRight /></span>
							</button>
						{:else if tabId === 'personalization'}
							<button
								role="tab"
								aria-controls="tab-personalization"
								aria-selected={selectedTab === 'personalization'}
								class="px-3 py-2 min-w-fit rounded-lg flex items-center gap-2 transition
								{selectedTab === 'personalization'
									? 'font-semibold text-gray-900 dark:text-white bg-gray-100 dark:bg-gray-800'
									: 'text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800/50'}"
								on:click={() => {
									selectTab('personalization');
								}}
							>
								<Face strokeWidth="2" />
								<span>{$i18n.t('Personalization')}</span>
								<span class="mobile-settings-chevron hidden"><ChevronRight /></span>
							</button>
						{:else if tabId === 'data_controls'}
							<button
								role="tab"
								aria-controls="tab-data-controls"
								aria-selected={selectedTab === 'data_controls'}
								class="px-3 py-2 min-w-fit rounded-lg flex items-center gap-2 transition
								{selectedTab === 'data_controls'
									? 'font-semibold text-gray-900 dark:text-white bg-gray-100 dark:bg-gray-800'
									: 'text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800/50'}"
								on:click={() => {
									selectTab('data_controls');
								}}
							>
								<DatabaseSettings strokeWidth="2" />
								<span>{$i18n.t('Data Controls')}</span>
								<span class="mobile-settings-chevron hidden"><ChevronRight /></span>
							</button>
						{:else if tabId === 'notifications' || tabId === 'updates'}
							<button role="tab" aria-controls={`tab-${tabId}`} aria-selected={selectedTab === tabId}
								class="px-3 py-2 min-w-fit rounded-lg flex items-center gap-2 transition {selectedTab === tabId ? 'font-semibold text-gray-900 dark:text-white bg-gray-100 dark:bg-gray-800' : 'text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800/50'}"
								on:click={() => selectTab(tabId)}>
								<svelte:component this={tabId === 'notifications' ? Bell : UpdateClock} className="size-4" />
								<span>{$i18n.t(tabId === 'notifications' ? 'Notifications' : 'Updates')}</span>
								<span class="mobile-settings-chevron hidden"><ChevronRight /></span>
							</button>
						{:else if tabId === 'about'}
							<button
								role="tab"
								aria-controls="tab-about"
								aria-selected={selectedTab === 'about'}
								class="px-3 py-2 min-w-fit rounded-lg flex items-center gap-2 transition
								{selectedTab === 'about'
									? 'font-semibold text-gray-900 dark:text-white bg-gray-100 dark:bg-gray-800'
									: 'text-gray-500 dark:text-gray-400 hover:text-gray-700 dark:hover:text-gray-200 hover:bg-gray-50 dark:hover:bg-gray-800/50'}"
								on:click={() => {
									selectTab('about');
								}}
							>
								<Info strokeWidth="2" />
								<span>{$i18n.t('About')}</span>
								<span class="mobile-settings-chevron hidden"><ChevronRight /></span>
							</button>
						{/if}
					{/each}
				{:else}
					<div class="text-center text-gray-500 mt-4">
						{$i18n.t('No results found')}
					</div>
				{/if}
			</div>
			<div class="settings-content min-w-0 flex-1 px-4 py-3 md:min-h-[22rem] max-h-[22rem] overflow-y-auto">
				{#if selectedTab === 'general'}
					<General
						{getModels}
						{saveSettings}
						on:save={() => {
							toast.success($i18n.t('Settings saved successfully!'));
						}}
					/>
				{:else if selectedTab === 'personalization'}
					<Personalization
						{saveSettings}
						on:save={() => {
							toast.success($i18n.t('Settings saved successfully!'));
							show = false;
						}}
					/>
				{:else if selectedTab === 'data_controls'}
					<DataControls {saveSettings} />
				{:else if selectedTab === 'notifications'}
					<Notifications {saveSettings} />
				{:else if selectedTab === 'updates'}
					<Updates {saveSettings} bind:job={updateJob} />
				{:else if selectedTab === 'about'}
					<About />
				{/if}
			</div>
		</div>
	</div>
</Modal>

<style>
	@media (max-width: 767px) {
		.settings-shell { height: 100%; display: flex; flex-direction: column; }
		.settings-close { display: none; }
		.settings-body { flex: 1; min-height: 0; }
		.tabs { display: flex; flex-direction: column; padding: 12px; gap: 4px; overflow-y: auto; }
		.tabs :global(button) { min-width: 0; min-height: 56px; width: 100%; padding: 12px; font-size: 15px; gap: 12px; color: inherit; background: transparent; font-weight: 500; }
		.tabs :global(button svg) { flex-shrink: 0; width: 20px; height: 20px; }
		.tabs :global(button span) { min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
		.mobile-settings-chevron { display: flex; margin-left: auto; color: var(--color-gray-400); }
		.settings-content { display: none; padding: 16px 20px 16px 28px; min-height: 0; max-height: none; }
		.mobile-settings-detail .tabs { display: none; }
		.mobile-settings-detail .settings-content { display: block; }
		.settings-content :global(.flex.w-full.justify-between) { gap: 0.75rem; }
		.settings-content :global(.flex.w-full.justify-between > :first-child) { min-width: 0; overflow-wrap: anywhere; }
		.settings-content :global(.flex.w-full.justify-between > :last-child) { flex-shrink: 0; }
	}


	.tabs::-webkit-scrollbar {
		display: none; /* for Chrome, Safari and Opera */
	}

	.tabs {
		-ms-overflow-style: none; /* IE and Edge */
		scrollbar-width: none; /* Firefox */
	}


</style>
