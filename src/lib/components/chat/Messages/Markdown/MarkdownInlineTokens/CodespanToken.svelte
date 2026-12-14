<script lang="ts">
	import { copyToClipboard, unescapeHtml } from '$lib/utils';
	import { Check } from '@lucide/svelte';
	import { useCopyFeedback } from '$lib/utils/copyFeedback';
	import { fade } from 'svelte/transition';

	import { getContext } from 'svelte';

	const i18n = getContext('i18n');
	const { copied, run } = useCopyFeedback();

	export let token;
	export let done = true;
</script>

<code in:fade={{ duration: done ? 0 : 100 }} class="codespan relative cursor-pointer focus-visible:outline"
	role="button" tabindex="0" aria-label={`${$i18n.t($copied ? 'Copied' : 'Copy')}: ${unescapeHtml(token.text)}`}
	on:click={() => run(() => copyToClipboard(unescapeHtml(token.text)))}
	on:keydown={(event) => {
		if (event.key !== 'Enter' && event.key !== ' ') return;
		event.preventDefault();
		void run(() => copyToClipboard(unescapeHtml(token.text)));
	}}>
	<span class:invisible={$copied}>{unescapeHtml(token.text)}</span>
	{#if $copied}<Check class="absolute inset-0 m-auto size-3" aria-hidden="true" />{/if}
</code>
