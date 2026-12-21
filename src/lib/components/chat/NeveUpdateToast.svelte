<script lang="ts">
	import { getContext } from 'svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import type { I18nStore } from '$lib/i18n';
	import ChevronRight from '$lib/components/icons/ChevronRight.svelte';
	import { getUpdateToastSummary, releaseExcerpt } from '$lib/utils/updateToast';
	const i18n = getContext<I18nStore>('i18n');

	export let version = '';
	export let notes = '';
	export let onClose: () => void = () => {};
	export let onOpen: () => void = () => {};
	$: summary = getUpdateToastSummary(version);
</script>

<div class="pointer-events-auto grid w-[20.75rem] max-w-[calc(100vw-2rem)] -translate-x-1 translate-y-5 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 rounded-xl border border-gray-200 bg-white px-4 py-3 text-gray-900 shadow-lg dark:border-gray-800 dark:bg-gray-900 dark:text-gray-100">
	<div class="min-w-0 self-center">
		<div class="flex items-center gap-2">
			<span class="truncate text-sm font-medium">{$i18n.t('Update available')}</span>
			<span class="shrink-0 rounded bg-black/[0.06] px-1.5 py-0.5 text-xs text-gray-600 dark:bg-white/10 dark:text-gray-300">{summary.primary.replace(/^(NeveAI|llama\.cpp)\s+/, '')}</span>
		</div>
		<div class="mt-0.5 truncate text-xs text-gray-500 dark:text-gray-400">{releaseExcerpt(notes) || summary.primary.split(' ')[0]}</div>
	</div>
	<div class="flex items-center gap-1">
		<button type="button" class="grid size-6 place-items-center rounded-md text-gray-500 transition hover:bg-gray-100 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-white" aria-label={$i18n.t('Close notification')} on:click={onClose}>
			<XMark className="size-4" />
		</button>
		<button type="button" class="grid size-6 place-items-center rounded-md text-gray-500 transition hover:bg-gray-100 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-800 dark:hover:text-white" aria-label={$i18n.t('Details')} on:click={onOpen}>
			<ChevronRight className="size-4" />
		</button>
	</div>
</div>
