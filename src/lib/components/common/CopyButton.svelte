<script lang="ts">
	import { getContext } from 'svelte';
	import { Check, Copy } from '@lucide/svelte';
	import type { Placement, Props as TippyProps } from 'tippy.js';
	import Clipboard from '$lib/components/icons/Clipboard.svelte';
	import { useCopyFeedback } from '$lib/utils/copyFeedback';
	import Tooltip from './Tooltip.svelte';

	export let write: () => boolean | Promise<boolean>;
	export let className = '';
	export let iconClass = 'size-4';
	export let strokeWidth = '2';
	export let icon: 'clipboard' | 'copy' = 'clipboard';
	export let labeled = false;
	export let tooltip = true;
	export let placement: Placement = 'top';
	export let tippyOptions: Partial<TippyProps> = {};
	export let scope: unknown = undefined;
	export let stopClick = false;
	export let stopMouseDown = false;

	const i18n = getContext('i18n');
	const { copied, run, reset } = useCopyFeedback();
	let previousScope = scope;
	$: if (scope !== previousScope) { previousScope = scope; reset(); }
	$: label = $i18n.t($copied ? 'Copied' : 'Copy');
</script>

{#snippet control()}
	<button type="button" class={className} aria-label={label} data-copy-state={$copied ? 'copied' : 'ready'}
		on:mousedown={(event) => { if (stopMouseDown) event.stopPropagation(); }}
		on:click={(event) => { if (stopClick) event.stopPropagation(); void run(write); }}>
		{#if $copied}
			<Check class={iconClass} {strokeWidth} aria-hidden="true" />
		{:else if icon === 'copy'}
			<Copy class={iconClass} {strokeWidth} aria-hidden="true" />
		{:else}
			<Clipboard className={iconClass} {strokeWidth} />
		{/if}
		{#if labeled}
			<span class="copy-label">
				<span aria-hidden="true" class="invisible">{$i18n.t('Copied')}</span>
				<span aria-hidden="true" class="invisible">{$i18n.t('Copy')}</span>
				<span>{label}</span>
			</span>
		{/if}
	</button>
{/snippet}

{#if tooltip}
	<Tooltip content={label} {placement} tippyOptions={{hideOnClick: false, ...tippyOptions}}>
		{@render control()}
	</Tooltip>
{:else}
	{@render control()}
{/if}

<style>
	.copy-label { display: inline-grid; }
	.copy-label > span { grid-area: 1 / 1; }
</style>
