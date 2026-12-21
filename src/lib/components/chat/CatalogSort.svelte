<script lang="ts">
	import { getContext } from 'svelte';
	import { DropdownMenu } from 'bits-ui';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import ArrowUpDown from '$lib/components/icons/ArrowUpDown.svelte';
	import CheckCircle from '$lib/components/icons/CheckCircle.svelte';
	import type { I18nStore } from '$lib/i18n';
	import type { CatalogOrder } from '$lib/apis/llamacpp';

	const i18n = getContext<I18nStore>('i18n');
	export let order: CatalogOrder | undefined;
	export let select: (order: CatalogOrder) => void;
	const options: [CatalogOrder, string][] = [
		['name', 'Name'], ['recent', 'Most recent'], ['downloads', 'Most downloaded']
	];
</script>

<div class="absolute right-2 top-0.5">
	<DropdownMenu.Root>
		<Tooltip content={$i18n.t('Sort models')}>
			<DropdownMenu.Trigger aria-label={$i18n.t('Sort models')} class="grid size-7 place-items-center rounded-md text-gray-500 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-gray-800">
				<ArrowUpDown className="size-3.5" />
			</DropdownMenu.Trigger>
		</Tooltip>
		<DropdownMenu.Content side="bottom" align="end" sideOffset={4} class="z-[10002] w-40 rounded-md border border-gray-100 dark:border-gray-800 bg-white dark:bg-gray-850 p-1 shadow-md text-sm text-gray-700 dark:text-gray-200">
			{#each options as [value, label]}
				<DropdownMenu.Item role="menuitemradio" aria-checked={order === value} class="flex items-center justify-between gap-2 rounded-sm px-3 py-1.5 cursor-pointer select-none hover:bg-gray-100 dark:hover:bg-gray-800" on:click={() => select(value)}>
					<span>{$i18n.t(label)}</span>
					<span class="size-4">{#if order === value}<CheckCircle strokeWidth="1.7" />{/if}</span>
				</DropdownMenu.Item>
			{/each}
		</DropdownMenu.Content>
	</DropdownMenu.Root>
</div>
