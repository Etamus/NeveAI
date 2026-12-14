<script lang="ts">
	import { getContext } from 'svelte';
	import { openArtifactIds, showArtifacts, showControls } from '$lib/stores';
	import Tooltip from './Tooltip.svelte';
	const i18n = getContext<any>('i18n');
	export let name: string;
	export let format: string;
	export let className = 'w-full max-w-[30rem]';
	export let artifactId: string | undefined = undefined;
	export let open: () => void;
	export let download: () => void;
	$: selected = !!artifactId && $showArtifacts && $showControls && $openArtifactIds.has(artifactId);
</script>

<div data-artifact-selected={selected || undefined} class="result relative rounded-lg text-gray-800 hover:bg-gray-100 dark:text-gray-100 dark:hover:bg-gray-800 {selected ? 'bg-gray-100 dark:bg-gray-800' : 'bg-gray-100/70 dark:bg-gray-800/70'} {className}">
	<button type="button" data-artifact-open={!!artifactId || undefined} class="flex min-h-14 w-full items-center gap-2.5 rounded-[inherit] py-2 pl-3 pr-12 text-left" on:click={open}>
		<span class="grid size-7 shrink-0 place-items-center rounded-md bg-black/[0.04] dark:bg-white/[0.05]"><slot /></span>
		<span class="grid min-w-0">
			<span class="truncate text-sm font-medium">{name}</span>
			<span class="truncate text-xs text-gray-500 dark:text-gray-400">{format}</span>
		</span>
	</button>
	<div class="save absolute inset-y-0 right-3 flex items-center gap-[4px]">
		<Tooltip content={$i18n.t('Download')}>
			<button type="button" aria-label={`${$i18n.t('Download')}: ${name}`} class="grid size-7 place-items-center rounded-md text-gray-600 hover:bg-black/5 dark:text-gray-300 dark:hover:bg-white/10" on:click={download}>
				<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="size-[18px]"><path stroke-linecap="round" stroke-linejoin="round" d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2M7 11l5 5 5-5M12 4v12"/></svg>
			</button>
		</Tooltip>
	</div>
</div>

<style>
	@media (hover: hover) {
		.result:not([data-artifact-selected]):not(:hover):not(:has(:focus-visible)) .save { opacity: 0; pointer-events: none; }
	}
</style>
