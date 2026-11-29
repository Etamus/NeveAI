<script lang="ts">
	import { onMount, getContext } from 'svelte';
	import SheetTabs from './SheetTabs.svelte';
	import OrbitingSpheres from './OrbitingSpheres.svelte';
	import { getFileContentById } from '$lib/apis/files';
	import { readBinarySpreadsheet, type BinarySheet } from '$lib/utils/binarySpreadsheet';

	export let id: string;
	const i18n = getContext<any>('i18n');
	let sheets: BinarySheet[] = [], index = 0, page = 0, failed = false;
	$: sheet = sheets[index];
	$: perPage = Math.max(1, Math.min(150, Math.floor(6000 / (sheet?.columns.length || 1))));
	$: pages = Math.ceil((sheet?.rows.length || 0) / perPage);
	onMount(() => {
		const controller = new AbortController();
		getFileContentById(id).then(buffer => readBinarySpreadsheet(buffer, controller.signal))
			.then(result => { sheets = result; failed = !result.length; })
			.catch(() => { if (!controller.signal.aborted) failed = true; });
		return () => controller.abort();
	});
</script>

{#if failed}
	<div class="p-4 text-sm text-gray-500">{$i18n.t('Failed to load Excel/CSV file. Please try downloading it instead.')}</div>
{:else if !sheet}
	<div class="grid h-full place-items-center"><OrbitingSpheres className="size-5" /></div>
{:else}
	<div class="flex h-full min-h-0 flex-col gap-2.5">
		{#if sheets.length > 1}
			<SheetTabs sheets={sheets.map(s => s.name)} selected={sheet.name} onSelect={name => { index = sheets.findIndex(s => s.name === name); page = 0; }} />
		{/if}
		<div class="office-preview min-h-0 flex-1 overflow-auto">
			<table><thead><tr><th></th>{#each sheet.columns as col}<th class="excel-col-hdr">{col.label}</th>{/each}</tr></thead>
				<tbody>{#each sheet.rows.slice(page * perPage, (page+1) * perPage) as [row, cells]}
					<tr><td class="excel-row-num">{row+1}</td>{#each sheet.columns as col}<td>{cells[col.c] ?? ''}</td>{/each}</tr>
				{/each}</tbody></table>
		</div>
		{#if pages > 1}
			<div class="flex items-center justify-center gap-3 text-sm text-gray-500">
				<button class="p-1.5 disabled:opacity-30" aria-label={$i18n.t('Previous')} disabled={!page} on:click={() => page--}>&lsaquo;</button>
				{page+1} / {pages}
				<button class="p-1.5 disabled:opacity-30" aria-label={$i18n.t('Next')} disabled={page+1 >= pages} on:click={() => page++}>&rsaquo;</button>
			</div>
		{/if}
	</div>
{/if}
