<script lang="ts">
	import SteppedSlider from './SteppedSlider.svelte';
	import { getContext, onMount } from 'svelte';
	import { fly } from 'svelte/transition';
	import type { I18nStore } from '$lib/i18n';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import Gauge from '$lib/components/icons/Gauge.svelte';
	import { mobile } from '$lib/stores';
	import Restore from '$lib/components/icons/Restore.svelte';
	import Bolt from '$lib/components/icons/SpeedBolt.svelte';
	import {
		getLocalModelLoadPreferences,
		isSpeculativeSpeedEnabled,
		initializeSpeculativePreferences,
		setSpeculativeSpeedEnabled,
		RESPONSE_SPEED_CHANGED
	} from '$lib/utils/llamacppLoadPreferences';
	import { REASONING_LEVELS, type ReasoningLevel } from '$lib/utils/reasoningModes';

	export let level: ReasoningLevel = 2;
	export let show = false;
	export let spacious = false;
	export let ongoing = false;
	export let effortBased = false;
	export let onLevelChange: (level: ReasoningLevel) => void;
	export let position: (node: HTMLElement) => { destroy?: () => void } | void;
	const i18n = getContext<I18nStore>('i18n');
	$: firstLevelLabel = effortBased ? `${$i18n.t('Raciocínio')} ${$i18n.t('Leve')}` : $i18n.t(REASONING_LEVELS[0]);
	$: levelLabel = level === 0 ? firstLevelLabel : `${$i18n.t('Raciocínio')} ${$i18n.t(REASONING_LEVELS[level])}`;
	let accelerationMode: 'normal' | 'speculative' = 'normal';
	$: accelerationLabel = $i18n.t(accelerationMode === 'normal' ? 'Normal' : 'Speculative');
	let predictionLocked = false;
	function syncPrediction() {
		const preferences = getLocalModelLoadPreferences();
		accelerationMode = isSpeculativeSpeedEnabled() ? 'speculative' : 'normal';
		predictionLocked = preferences.contextShift === 'on';
	}
	onMount(() => {
		initializeSpeculativePreferences();
		syncPrediction();
		window.addEventListener(RESPONSE_SPEED_CHANGED, syncPrediction);
		window.addEventListener('storage', syncPrediction);
		return () => {
			window.removeEventListener(RESPONSE_SPEED_CHANGED, syncPrediction);
			window.removeEventListener('storage', syncPrediction);
		};
	});
	function chooseLevel(value: number) {
		onLevelChange(value as ReasoningLevel);
	}
	function resetDefinitions() {
		setSpeculativeSpeedEnabled(false, { reset: true });
		chooseLevel(0);
	}
</script>

<svelte:window
	on:keydown={(e) => {
		if (show && e.key === 'Escape') {
			show = false;
			document.querySelector<HTMLButtonElement>('#thinking-dropdown-container > button')?.focus();
		}
	}}
/>

<div class="relative flex items-center self-center" class:mr-1.5={spacious} id="thinking-dropdown-container">
	{#if $mobile}
		<button type="button" class="mobile-reasoning-toggle" class:enabled={level > 0}
			aria-label={levelLabel} aria-pressed={level > 0}
			on:click|preventDefault={() => { show = false; chooseLevel(level > 0 ? 0 : 1); }}>
			<Gauge className="size-[26px]" />
		</button>
	{:else}
	<button
		type="button"
		aria-label={levelLabel}
		aria-expanded={show}
		aria-controls="reasoning-dropdown"
		class="flex items-center gap-1.5 px-2.5 py-1.5 rounded-full transition cursor-pointer bg-transparent text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800"
		style="font-size: 0.79rem; font-family: 'Segoe UI', 'Vazirmatn', sans-serif; font-weight: 400; white-space: nowrap;"
		on:click|preventDefault={() => {
			show = !show;
		}}
	>
		{#if accelerationMode !== 'normal' && !predictionLocked}
			<span class="flex shrink-0" data-acceleration-icon aria-hidden="true"><Bolt className="size-3.5" filled={true} /></span>
		{/if}
		<span class="text-gray-700 dark:text-gray-200">
			{#if level === 0 && !effortBased}{firstLevelLabel}{:else}
				<span class="reasoning-mode-name">{$i18n.t('Raciocínio')}{' '}</span><span class="text-gray-500 dark:text-gray-400">{$i18n.t(level === 0 ? 'Leve' : REASONING_LEVELS[level])}</span>
			{/if}
		</span>
		<svg
			xmlns="http://www.w3.org/2000/svg"
			viewBox="0 0 20 20"
			fill="currentColor"
			class="size-3.5 shrink-0 transition-transform {show ? '' : 'rotate-180'}"
			aria-hidden="true"
			><path
				fill-rule="evenodd"
				d="M14.78 12.78a.75.75 0 0 1-1.06 0L10 9.06l-3.72 3.72a.75.75 0 0 1-1.06-1.06l4.25-4.25a.75.75 0 0 1 1.06 0l4.25 4.25a.75.75 0 0 1 0 1.06Z"
				clip-rule="evenodd"
			/></svg
		>
	</button>
	{/if}
	{#if show && !$mobile}
		<div
			id="reasoning-dropdown"
			use:position
			role="dialog"
			tabindex="-1"
			aria-label={$i18n.t('Raciocínio')}
			class="fixed z-50 w-[15.5rem] overflow-hidden rounded-md border border-gray-100 bg-white p-1 text-sm text-gray-700 shadow-md dark:border-gray-800 dark:bg-gray-850 dark:text-gray-200"
			style="font-family: 'Segoe UI', sans-serif;"
			transition:fly={{ y: ongoing ? 5 : -5, duration: 150 }}
			on:click|stopPropagation
			on:keydown={(e) => {
				if (e.key === 'Escape') {
					e.stopPropagation();
					show = false;
					document
						.querySelector<HTMLButtonElement>('#thinking-dropdown-container > button')
						?.focus();
				}
			}}
		>
			<div class="flex items-center justify-between px-1 pt-1">
				<Tooltip content={`${$i18n.t('Velocidade')}: <span class="text-gray-400">${accelerationLabel}</span>`} tippyOptions={{ hideOnClick: false }}>
					<button
						id="reasoning-speed-control"
						type="button"
						class="reasoning-tool reasoning-speed-tool"
						class:accelerated={accelerationMode !== 'normal'}
						disabled={predictionLocked}
						aria-label={`${$i18n.t('Velocidade')}: ${accelerationLabel}`}
						aria-pressed={accelerationMode !== 'normal'}
						data-mode={accelerationMode}
						on:click={() => setSpeculativeSpeedEnabled(accelerationMode === 'normal')}
					>
						<Bolt className="size-[21px]" filled={accelerationMode !== 'normal'} />
					</button>
				</Tooltip>
				<Tooltip content={$i18n.t('Reset')}>
					<button id="reasoning-reset-control" type="button" class="reasoning-tool" aria-label={$i18n.t('Reset')} on:click={resetDefinitions}>
						<Restore className="size-[18px]" />
					</button>
				</Tooltip>
			</div>
			<div class="px-2 -mt-2 pb-4">
				<div
					class="reasoning-level-label mb-3 text-center text-sm leading-5 text-gray-800 dark:text-gray-100"
					data-reasoning-level-label
				>
					{#if level === 0 && !effortBased}{firstLevelLabel}{:else}
						{$i18n.t('Raciocínio')} <span class="text-gray-500 dark:text-gray-400">{$i18n.t(level === 0 ? 'Leve' : REASONING_LEVELS[level])}</span>
					{/if}
				</div>
				<SteppedSlider {level} max={3} label={$i18n.t('Raciocínio')} valueText={levelLabel}
					animated={accelerationMode === 'speculative' && !predictionLocked} choose={chooseLevel} />
			</div>
		</div>
	{/if}
</div>

<style>
	.mobile-reasoning-toggle {
		display: grid; place-items: center; width: 38px; height: 38px;
		box-sizing: border-box; aspect-ratio: 1; min-width: 38px; min-height: 38px;
		max-width: 38px; max-height: 38px;
		padding: 0; flex: 0 0 38px; border-radius: 50%;
		color: rgb(115 115 115); background: transparent;
	}
	.mobile-reasoning-toggle:hover { background: rgb(0 0 0 / 6%); }
	:global(.dark) .mobile-reasoning-toggle:hover { background: rgb(255 255 255 / 6%); }
	.mobile-reasoning-toggle.enabled { color: rgb(59 130 246); }
	.reasoning-tool {
		position: relative;
		/* The raised effort label must not cover the buttons' hit areas. */
		z-index: 1;
		display: flex;
		align-items: center;
		justify-content: center;
		width: 30px;
		height: 30px;
		border-radius: 6px;
		color: rgb(107 114 128);
	}
	.reasoning-tool:hover { background: rgb(243 244 246); }
	:global(.dark) .reasoning-tool { color: rgb(163 163 163); }
	:global(.dark) .reasoning-tool:hover { background: rgb(255 255 255 / 0.06); }
	.reasoning-tool.accelerated, :global(.dark) .reasoning-tool.accelerated { color: rgb(59 130 246); }
	.reasoning-tool:disabled { opacity: 0.45; cursor: not-allowed; background: transparent; }
	.reasoning-tool.reasoning-speed-tool {
		box-sizing: border-box;
		width: 32px;
		height: 32px;
		min-width: 32px;
		min-height: 32px;
		flex: 0 0 32px;
		padding: 0;
	}
	.reasoning-speed-tool :global(svg) { display: block; flex: none; }
	.reasoning-level-label { position: relative; top: -5px; }
	@media (prefers-reduced-motion: reduce) {
		button {
			transition: none;
		}
	}
</style>
