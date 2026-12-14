<script lang="ts">
	import { getContext } from 'svelte';
	import { Play } from '@lucide/svelte';
	import type { I18nStore } from '$lib/i18n';
	import Pause from '$lib/components/icons/Pause.svelte';
	import XCircle from '$lib/components/icons/XCircle.svelte';

	const i18n = getContext<I18nStore>('i18n');
	const buttonClass = 'grid size-7 shrink-0 place-items-center rounded-md text-gray-500 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800';
	export let paused = false;
	export let busy = false;
	export let toast = false;
	export let onToggle: () => void;
	export let onCancel: () => void;
	$: toggleLabel = $i18n.t(paused ? 'Resume' : 'Pause');
</script>

<button class={buttonClass} type="button" title={toggleLabel} aria-label={toggleLabel}
	aria-disabled={busy || undefined} data-toast-pause-download={toast || undefined}
	data-pause-download={!toast && !paused || undefined} data-resume-download={!toast && paused || undefined}
	on:click={() => { if (!busy) onToggle(); }}>
	<span class:contents={!paused} class:hidden={paused}><Pause /></span>
	<span class:contents={paused} class:hidden={!paused}><Play class="size-4" /></span>
</button>
<button class={buttonClass} type="button" title={$i18n.t('Cancel')} aria-label={$i18n.t('Cancel')}
	aria-disabled={busy || undefined} data-toast-cancel-download={toast || undefined} data-cancel-download={!toast || undefined}
	on:click={() => { if (!busy) onCancel(); }}>
	<XCircle />
</button>
