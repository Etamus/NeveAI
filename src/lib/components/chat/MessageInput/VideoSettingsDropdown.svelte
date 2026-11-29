<script lang="ts">
	import { createEventDispatcher, getContext } from 'svelte';
	import { videoResolutions, videoDurations, type VideoResolution, type VideoDuration } from '$lib/utils/videoGeneration';
	import SteppedSlider from './SteppedSlider.svelte';
	import { fly } from 'svelte/transition';
	import type { I18nStore } from '$lib/i18n';

	const i18n = getContext<I18nStore>('i18n');
	const dispatch = createEventDispatcher();
	export let resolution: VideoResolution = '352p';
	export let duration: VideoDuration = '5s';
	export let open = false;
	export let ongoing = false;
	export let positionDropdown: (node: HTMLElement) => { destroy(): void } | void;
	let trigger: HTMLButtonElement;

</script>

<svelte:window on:keydown={(event) => {
	if (open && event.key === 'Escape') {
		open = false;
		trigger?.focus();
	}
}} />

	<button
		bind:this={trigger}
		type="button"
		class="flex items-center gap-1.5 px-2 py-[7px] text-[0.8125rem] text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800 rounded-full whitespace-nowrap"
		aria-label={`${$i18n.t('Video resolution')}, ${$i18n.t('Video duration')}`}
		aria-expanded={open}
		aria-controls={open ? 'video-settings-panel' : undefined}
		on:click|preventDefault={() => {
			const next = !open;
			dispatch('open');
			open = next;
		}}
	>
		<span>{resolution}<span class="mx-1 text-gray-400 dark:text-gray-500">•</span>{duration}</span>
		<svg viewBox="0 0 20 20" fill="currentColor"
			class="size-3.5 shrink-0 transition-transform duration-150 {open ? '' : 'rotate-180'}" aria-hidden="true">
			<path fill-rule="evenodd" d="M14.78 12.78a.75.75 0 0 1-1.06 0L10 9.06l-3.72 3.72a.75.75 0 0 1-1.06-1.06l4.25-4.25a.75.75 0 0 1 1.06 0l4.25 4.25a.75.75 0 0 1 0 1.06Z" clip-rule="evenodd" />
		</svg>
	</button>
	{#if open}
		<div
			id="video-settings-panel"
			use:positionDropdown
			transition:fly={{ y: ongoing ? 5 : -5, duration: 150 }}
			class="fixed z-50 w-[15.5rem] overflow-hidden rounded-md border border-gray-100 bg-white p-1 text-sm text-gray-700 shadow-md dark:border-gray-800 dark:bg-gray-850 dark:text-gray-200"
			style="font-family: 'Segoe UI', sans-serif;"
		>
			<div class="space-y-4 px-2 pt-3 pb-4">
				<div>
					<div class="mb-2 text-center text-sm leading-5">{$i18n.t('Resolution')} <span class="text-gray-500 dark:text-gray-400">{resolution}</span></div>
					<SteppedSlider level={videoResolutions.indexOf(resolution)} max={videoResolutions.length - 1}
						label={$i18n.t('Video resolution')} valueText={resolution} choose={(i) => resolution = videoResolutions[i]} />
				</div>
				<div>
					<div class="mb-2 text-center text-sm leading-5">{$i18n.t('Duration')} <span class="text-gray-500 dark:text-gray-400">{duration}</span></div>
					<SteppedSlider level={videoDurations.indexOf(duration)} max={videoDurations.length - 1}
						label={$i18n.t('Video duration')} valueText={duration} choose={(i) => duration = videoDurations[i]} />
				</div>
			</div>
		</div>
	{/if}
