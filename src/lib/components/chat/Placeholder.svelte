<script lang="ts">
	import { marked } from 'marked';

	import { getContext, createEventDispatcher } from 'svelte';
	import { fade } from 'svelte/transition';

	const dispatch = createEventDispatcher();

	import { getChatList } from '$lib/apis/chats';

	import { user, config, settings, models as _models, temporaryChatEnabled, selectedFolder, chats, currentChatPage } from '$lib/stores';
	import type { Model } from '$lib/stores';
	import { getUserFirstName } from '$lib/utils/user';

	import MessageInput from './MessageInput.svelte';
	import FolderPlaceholder from './Placeholder/FolderPlaceholder.svelte';
	import FolderTitle from './Placeholder/FolderTitle.svelte';
	import ImageIcon from '../icons/Image.svelte';
	import AcademicCap from '../icons/AcademicCap.svelte';
	import GlobeAlt from '../icons/GlobeAlt.svelte';
	import Video from '../icons/Video.svelte';
	import MusicNote from '../icons/MusicNote.svelte';
	import Cube from '../icons/Cube.svelte';
	import EditFile from '$lib/components/icons/EditFile.svelte';
	import XMark from '../icons/XMark.svelte';
	import { dismissedSuggestions, dismissSuggestion, integrationSuggestionUsage, loadIntegrationSuggestionUsage, getIntegrationSuggestions, type SuggestionIntegration } from '$lib/utils/integrationSuggestions';
	const suggestionOptions = {
		stable_diffusion: { label: 'Create an image', icon: ImageIcon },
		guided_learning: { label: 'Learn something new', icon: AcademicCap },
		web_search: { label: 'Search the web', icon: GlobeAlt },
		video_generation: { label: 'Create a video', icon: Video },
		music_generation: { label: 'Create music', icon: MusicNote },
		model3d_generation: { label: 'Create a 3D model', icon: Cube },
		file_generation: { label: 'Edit a file', icon: EditFile }
	};

	import type { I18nStore } from '$lib/i18n';
	const i18n = getContext<I18nStore>('i18n');

	export let createMessagePair: Function;
	export let stopResponse: Function;

	export let autoScroll = false;

	export let atSelectedModel: Model | undefined;
	export let selectedModels: string[] = [];

	export let history: any;

	export let prompt = '';
	export let files: any[] = [];
	export let messageInput = null;

	export let selectedToolIds: string[] = [];

	export let showCommands = false;

	export let learningEnabled = false;
	export let fileGenerationEnabled = false;
	export let webSearchEnabled = false;
	export let deepSearchEnabled = false;
	export let stableDiffusionEnabled = false;
	export let stableDiffusionQuality: 'qwen_image_2s' | 'qwen_image_2_1_official' = 'qwen_image_2s';
	export let stableDiffusionStyle: 'none' = 'none';
	export let stableDiffusionResolution: '1:1' | '16:9' | '9:16' | '4:3' | '3:4' = '1:1';
	export let stableDiffusionModeOptions: import('$lib/utils/imageModes').ImageModeOptions = { mode: 'normal' };
	export let musicGenerationEnabled = false;
	export let videoGenerationEnabled = false;
	export let model3dEnabled = false;
	import type { Model3dQuality } from '$lib/utils/model3dQuality';
	export let model3dQuality: Model3dQuality = 'standard';
	export let videoGenerationModel: import('$lib/utils/videoGeneration').VideoGenerationModel = 'vdn_h3';
	export let videoGenerationResolution: import('$lib/utils/videoGeneration').VideoResolution = '352p';
	export let videoGenerationDuration: import('$lib/utils/videoGeneration').VideoDuration = '5s';
	export let videoGenerationAspectRatio: '16:9' | '9:16' = '16:9';
	export let onNativeIntegrationChange: Function = () => {};
	export let thinkingEnabled = true;
	export let thinkingExtendedEnabled = true;
	export let thinkingUnlimitedEnabled = false;
	export let thinkingMaximumEnabled = false;

	export let onUpload: Function = (e) => {};
	export let onSelect = (e) => {};
	export let onChange = (e) => {};

	export let sendDisabled = false;

	export let dragged = false;

	let models = [];
	let selectedModelIdx = 0;

	$: if (selectedModels.length > 0) {
		selectedModelIdx = models.length - 1;
	}

	$: models = selectedModels.map((id) => $_models.find((m) => m.id === id));
	$: userName = getUserFirstName($user?.name);
	$: loadIntegrationSuggestionUsage($user?.id);
	$: allowedSuggestions = [
		...($config?.features?.enable_stable_diffusion && ($user?.role === 'admin' || $user?.permissions?.features?.stable_diffusion) ? ['stable_diffusion'] : []),
		...($user?.role === 'admin' || ($user?.permissions?.features?.guided_learning ?? true) ? ['guided_learning'] : []),
		...($user?.role === 'admin' || $user?.permissions?.features?.web_search ? ['web_search'] : []),
		...($config?.features?.enable_video_generation && ($user?.role === 'admin' || $user?.permissions?.features?.video_generation) ? ['video_generation'] : []),
		...($config?.features?.enable_music_generation && ($user?.role === 'admin' || $user?.permissions?.features?.music_generation) ? ['music_generation'] : []),
		...($config?.features?.enable_model3d_generation && $user?.role === 'admin' ? ['model3d_generation'] : []),
		'file_generation'
	] as SuggestionIntegration[];
	$: suggestedIntegrations = getIntegrationSuggestions($integrationSuggestionUsage[$user?.id ?? ''], allowedSuggestions, $dismissedSuggestions[$user?.id ?? '']);
	$: showIntegrationSuggestions = ($settings?.enableSuggestions ?? true) && !prompt && !files.length && !fileGenerationEnabled && !$temporaryChatEnabled && !$selectedFolder && !webSearchEnabled && !deepSearchEnabled &&
		!learningEnabled && !stableDiffusionEnabled && !musicGenerationEnabled &&
		!videoGenerationEnabled && !model3dEnabled && selectedToolIds.length === 0;
	$: greeting = userName
		? $i18n.t('What would you like to explore today, {{name}}?', { name: userName })
		: $i18n.t('What would you like to explore today?');

	function rememberCompactSlot(node: HTMLElement) {
		const measure = () => {
			if (!node.querySelector('#message-input-container.flex-row')) return;
			const h = node.getBoundingClientRect().height;
			if (h > 0) {
				node.style.setProperty('--resting-home-height', h + 'px');
				node.style.setProperty('--resting-stack-height', node.firstElementChild!.getBoundingClientRect().height + 'px');
				node.dataset.restingSlot = '';
			}
		};
		const observer = new ResizeObserver(measure);
		observer.observe(node);
		measure();
		return { destroy: () => observer.disconnect() };
	}
</script>

<div use:rememberCompactSlot class:project-home={!!$selectedFolder} class="chat-placeholder m-auto w-full max-w-6xl px-2 @2xl:px-20 -translate-y-20 py-24 text-center">
	<div
		class="w-full text-3xl text-gray-800 dark:text-gray-100 text-center flex items-center gap-4"
	>
		<div class="welcome-stack w-full flex flex-col justify-center items-center">
			{#if $selectedFolder}
				<FolderTitle
					folder={$selectedFolder}
					onUpdate={async (folder) => {
						currentChatPage.set(1);
						await chats.set(await getChatList(localStorage.token, 1));
					}}
					onDelete={async () => {
						await chats.set(await getChatList(localStorage.token, $currentChatPage));
						currentChatPage.set(1);

						selectedFolder.set(null);
					}}
				/>
			{:else}
				<div class="welcome-heading flex w-full max-w-full flex-col items-center justify-center px-5 mb-8">
					<div
						class="max-w-full break-words whitespace-normal sm:overflow-hidden sm:text-ellipsis sm:whitespace-nowrap pb-1 {$temporaryChatEnabled ? 'text-3xl' : 'text-[1.75rem]'} leading-[1.25]"
						in:fade={{ duration: 100 }}
					>
						{$temporaryChatEnabled
							? $i18n.t('Temporary Chat')
							: greeting}
					</div>
					{#if $temporaryChatEnabled}
						<div class="mt-2 text-sm font-normal text-gray-500 dark:text-gray-400" in:fade={{ duration: 100 }}>
							{$i18n.t("This chat won't appear in history and your messages will not be saved.")}
						</div>
					{/if}
				</div>


			{/if}

			<div class="relative text-base font-normal @md:max-w-2xl w-full py-3 {atSelectedModel ? 'mt-2' : ''}">
				<MessageInput
					bind:this={messageInput}
					{history}
					{selectedModels}
					bind:files
					bind:prompt
					bind:autoScroll
					bind:selectedToolIds
					bind:learningEnabled
					bind:fileGenerationEnabled
					bind:webSearchEnabled
					bind:deepSearchEnabled
					bind:stableDiffusionEnabled
					bind:stableDiffusionQuality
					bind:stableDiffusionStyle
					bind:stableDiffusionResolution
					bind:stableDiffusionModeOptions
					bind:musicGenerationEnabled
					bind:videoGenerationEnabled
					bind:model3dEnabled
					bind:model3dQuality
					bind:videoGenerationModel
					bind:videoGenerationResolution
					bind:videoGenerationDuration
					bind:videoGenerationAspectRatio
					{onNativeIntegrationChange}
					bind:thinkingEnabled
					bind:thinkingExtendedEnabled
					bind:thinkingUnlimitedEnabled
					bind:thinkingMaximumEnabled
					bind:atSelectedModel
					bind:showCommands
					bind:dragged
					{stopResponse}
					{createMessagePair}
					{sendDisabled}
					placeholder={$i18n.t('How can I help you today?')}
					{onChange}
					{onUpload}
					on:submit={(e) => {
						dispatch('submit', e.detail);
					}}
				/>
				{#if showIntegrationSuggestions && suggestedIntegrations.length}
					<div data-new-chat-suggestions class="absolute inset-x-2.5 top-full mt-3 flex flex-col gap-1 text-left text-sm text-gray-500 dark:text-gray-400">
						<!-- Keep the hovered remove button in place as the next suggestion moves up. -->
						{#each suggestedIntegrations as integration}
							<div class="group/suggestion flex items-center rounded-[12px] pr-2 hover:bg-gray-100/29 hover:text-gray-900 has-[:focus-visible]:bg-gray-100/45 dark:hover:bg-gray-850/59 dark:hover:text-gray-100 dark:has-[:focus-visible]:bg-gray-850/80">
							<button type="button" data-suggest-integration={integration} class="suggestion-row grid min-h-11 min-w-0 flex-1 items-center gap-2 rounded-[inherit] py-3 text-left" on:click={() => onNativeIntegrationChange(integration)}>
								<span class="grid size-4 place-items-center justify-self-center">
									{#if integration === 'video_generation'}
										<Video showPlay={false} />
									{:else}
										<svelte:component this={suggestionOptions[integration].icon} className="size-4" strokeWidth="1.5" />
									{/if}
								</span><span>{$i18n.t(suggestionOptions[integration].label)}</span>
							</button>
							<button type="button" aria-label={`${$i18n.t('Remove')}: ${$i18n.t(suggestionOptions[integration].label)}`} class="pointer-events-none grid size-8 shrink-0 cursor-pointer place-items-center rounded-full text-gray-500 opacity-0 hover:text-[color-mix(in_srgb,var(--color-gray-400)_80%,var(--color-gray-500))] group-hover/suggestion:pointer-events-auto group-hover/suggestion:opacity-100 group-has-[:focus-visible]/suggestion:pointer-events-auto group-has-[:focus-visible]/suggestion:opacity-100 dark:text-gray-400 dark:hover:text-gray-200" on:click={() => dismissSuggestion($user?.id, integration)}>
								<XMark className="size-4" />
							</button>
							</div>
						{/each}
					</div>
				{/if}
			</div>
		</div>
	</div>

	{#if $selectedFolder}
		<div
			class="mx-auto px-4 md:max-w-2xl md:px-6 font-primary min-h-62"
			in:fade={{ duration: 200, delay: 200 }}
		>
			<FolderPlaceholder folder={$selectedFolder} />
		</div>
	{/if}
</div>

<style>
	/* End the expanded stack at the resting slot; if space runs out let it grow in flow. */
	:global(.chat-placeholder[data-resting-slot]:not(.project-home):has(#message-input-container.flex-col)) {
		align-self: flex-start;
		margin-block: 0;
		min-height: calc(50% + var(--resting-home-height) / 2);
		display: flex;
		flex-direction: column;
		justify-content: flex-end;
	}
	:global(.chat-placeholder[data-resting-slot]:not(.project-home):has(#message-input-container.flex-col)) .welcome-stack {
		display: grid;
		grid-template: auto minmax(0.625rem, 1fr) auto / minmax(0, 1fr);
		min-height: var(--resting-stack-height);
		justify-items: center;
	}
	:global(.chat-placeholder[data-resting-slot]:not(.project-home):has(#message-input-container.flex-col)) .welcome-heading {
		margin-bottom: 0;
	}
	.welcome-stack > .welcome-heading + div { grid-row: 3; }
	:global(html:not(.dark)) .chat-placeholder :global(#message-input-container) {
		box-shadow: none;
	}
	.suggestion-row {
		grid-template-columns: 36px minmax(0, 1fr);
		padding-inline: calc(0.625rem + 1px);
	}
	@media (max-width: 767px) {
		.suggestion-row { grid-template-columns: 38px minmax(0, 1fr); padding-inline: calc(0.5rem + 1px); }
		.chat-placeholder { transform: none; translate: none; padding-block: 2rem; }
		.chat-placeholder :global(.text-\[1\.75rem\]),
		.chat-placeholder :global(.text-3xl) { font-size: 1.375rem; }
	}
	@media (max-width: 767px) and (max-height: 500px) {
		.chat-placeholder { padding-block: 0.75rem; }
		.chat-placeholder :global(.mb-8) { margin-bottom: 1rem; }
	}
</style>
