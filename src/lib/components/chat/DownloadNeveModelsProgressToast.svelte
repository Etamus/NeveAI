<script lang="ts">
	import DownloadTransferControls from './DownloadTransferControls.svelte';

	export let name = 'Modelo';
	export let progress = 0;
	export let label = '';
	export let cancelling = false;
	export let paused = false;
	export let onCancel: () => void = () => {};
	export let onPause: () => void = () => {};

	$: percent = Math.min(100, Math.max(0, Math.round((progress || 0) * 100)));
</script>

<div
	data-model-download-toast
	class="pointer-events-auto w-[20.75rem] max-w-[calc(100vw-2rem)] -translate-x-1 translate-y-5 rounded-xl border border-gray-200 bg-white px-4 py-3 text-gray-900 shadow-lg dark:border-gray-800 dark:bg-gray-900 dark:text-gray-100"
>
	<div class="flex min-w-0 items-center gap-3">
		<div class="min-w-0 flex-1">
			<div class="truncate text-sm font-medium">{name}</div>
		</div>

		<div class="flex shrink-0 items-center gap-1">
			<DownloadTransferControls toast {paused} busy={cancelling} onToggle={onPause} {onCancel} />
		</div>
	</div>

	<div data-toast-progress-bar class="mt-2 h-1.5 overflow-hidden rounded-full bg-gray-100 dark:bg-gray-800">
		<div class="h-full rounded-full bg-black transition-all dark:bg-white" style="width: {percent}%"></div>
	</div>
	<div data-toast-progress-label class="mt-2 flex items-center justify-between gap-3 text-xs text-gray-500 dark:text-gray-400">
		<span class="truncate">{label}</span>
		<span class="shrink-0 text-right">{percent}%</span>
	</div>
</div>
