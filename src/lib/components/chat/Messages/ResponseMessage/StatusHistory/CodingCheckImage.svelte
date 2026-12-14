<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { NEVEAI_API_BASE_URL } from '$lib/constants';
	import type { CodingCheckScreenshot } from '$lib/utils/projectAgentSteps';

	export let evidence: CodingCheckScreenshot;
	const i18n = getContext('i18n');
	let button: HTMLButtonElement;
	let src = '';
	let expanded = false;
	let failed = false;
	const inline = (value?: string) => !!value && value.length <= 700_000 && /^[A-Za-z0-9+/]+={0,2}$/.test(value);

	onMount(() => {
		const controller = new AbortController();
		let objectUrl: string;
		const load = async () => {
			if (inline(evidence.inline)) { src = `data:image/webp;base64,${evidence.inline}`; return; }
			if (!evidence.file_id || !/^[a-f0-9-]{36}$/i.test(evidence.file_id)) { failed = true; return; }
			try {
				const res = await fetch(`${NEVEAI_API_BASE_URL}/files/${evidence.file_id}/content`, {
					signal: controller.signal, redirect: 'error', credentials: 'include',
					headers: localStorage.token ? { authorization: `Bearer ${localStorage.token}` } : {}
				});
				if (!res.ok || res.headers.get('content-type') !== 'image/webp') throw new Error();
				const blob = await res.blob();
				if (blob.size > 512 * 1024) throw new Error();
				if (!controller.signal.aborted) src = objectUrl = URL.createObjectURL(blob);
			} catch {
				if (!controller.signal.aborted) failed = true;
			}
		};
		const observer = new IntersectionObserver(entries => {
			if (!entries.some(entry => entry.isIntersecting)) return;
			observer.disconnect();
			void load();
		}, { rootMargin: '160px' });
		observer.observe(button);
		return () => {
			observer.disconnect();
			controller.abort();
			if (objectUrl) URL.revokeObjectURL(objectUrl);
		};
	});
</script>

{#if !failed}
	<button type="button" bind:this={button} data-coding-check-screenshot aria-expanded={expanded}
		aria-label={$i18n.t(expanded ? 'Reduce browser screenshot' : 'Enlarge browser screenshot')}
		class="capture mt-1.5 mb-1.5 block overflow-hidden rounded-md border border-gray-200 bg-gray-100 dark:border-white/10 dark:bg-white/5"
		style:--capture-width={expanded ? '36rem' : '12rem'}
		disabled={!src} on:click={() => { expanded = !expanded; }}>
		{#if src}
			<img {src} width="960" height="640" alt={$i18n.t('Browser check screenshot')} on:error={() => failed = true} />
		{/if}
	</button>
{/if}

<style>
	.capture {
		position: relative;
		inline-size: min(100%, var(--capture-width));
		aspect-ratio: 3 / 2;
		/* Keep height changes on whole physical pixels at 100%, 125%, 150% and 175% display scaling. */
		block-size: round(down, calc(min(100cqw, var(--capture-width)) * 2 / 3), 4px);
	}
	.capture img {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
		margin: 0;
		object-fit: cover;
	}
</style>
