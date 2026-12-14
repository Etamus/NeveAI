<script>
	import { slide } from 'svelte/transition';
	import { quintOut, sineInOut } from 'svelte/easing';
	import { notifyChatLayout } from '$lib/utils/notifyChatLayout';
	import { isFileEditStep, visibleProjectSteps } from '$lib/utils/projectAgentSteps';
	import CodingCheckImage from './StatusHistory/CodingCheckImage.svelte';
	import { getContext } from 'svelte';
	const i18n = getContext('i18n');

	import StatusItem from './StatusHistory/StatusItem.svelte';
	export let statusHistory = [];
	export let expand = false;
	export let messageDone = false;
	$: projectSteps = visibleProjectSteps(statusHistory ?? [], label => $i18n.t(label, { nsSeparator: false }));

	let showHistory = true;

	$: if (expand) {
		showHistory = true;
	} else {
		showHistory = false;
	}

	let history = [];
	let status = null;
	let visibleHistory = [];

	const isQueryingStatus = (item) => {
		const action = String(item?.action ?? '')
			.trim()
			.toLowerCase();
		const description = String(item?.description ?? '')
			.trim()
			.toLowerCase();

		return (
			action === 'queries_generated' || description === 'querying' || description === 'consultando'
		);
	};

	$: visibleHistory = (history ?? [])
		.filter((item) => !isFileEditStep(item?.action) && item?.hidden !== true && !isQueryingStatus(item))
		.reduce((items, item) => {
			const previous = items.at(-1);
			if (
				previous?.action === item?.action &&
				previous?.description === item?.description
			) {
				items[items.length - 1] = item;
			} else {
				items.push(item);
			}
			return items;
		}, []);
	$: status = visibleHistory.at(-1) ?? null;
	$: isMediaStatus =
		['stable_diffusion', 'video_generation', 'music_generation', 'model3d_generation'].includes(
			String(status?.action ?? '').trim().toLowerCase()
		);

	$: isPreparingFile = status?.action === 'file_generation' && !status?.done;
	$: hasOwnResults = status?.action === 'web_search' && Boolean(status.urls || status.items);
	$: hasExpandableHistory = (visibleHistory.length > 1 || status?.queries?.length > 0) && !isMediaStatus && !isPreparingFile && !hasOwnResults;
	$: if (!hasExpandableHistory) {
		showHistory = false;
	}

	$: if (
		(statusHistory?.length ?? 0) !== history.length ||
		JSON.stringify(statusHistory ?? []) !== JSON.stringify(history)
	) {
		history = statusHistory ?? [];
	}
</script>

{#if projectSteps.length}
	<div data-project-agent-steps role="group" aria-label={$i18n.t('Steps')} aria-live="polite" class="flex flex-col gap-1 py-1 text-sm text-gray-600 dark:text-gray-300">
		{#each projectSteps as item (item.description)}
			<div class="flow-root min-w-0 break-words" class:capture-row={!!item.screenshot} class:live-edit-step={!messageDone}>
				<span class:shimmer={!messageDone && item.active}>{item.description}</span>
				{#if item.screenshot}
					<CodingCheckImage evidence={item.screenshot} />
				{/if}
			</div>
		{/each}
	</div>
{/if}

<style>
	.capture-row { container-type: inline-size; }
	@media (prefers-reduced-motion: no-preference) {
		.live-edit-step { animation: edit-step-in 130ms ease-out 60ms backwards; }
		@keyframes edit-step-in { from { opacity: 0; } to { opacity: 1; } }
	}
</style>

{#if visibleHistory.length > 0 && status}
	{#if status?.hidden !== true}
		<div class="flex flex-col w-full">
			{#if !hasExpandableHistory}
				<div class="w-full cursor-default select-none">
					<div class="flex items-start gap-2">
						<StatusItem {status} />
					</div>
				</div>
			{:else}
				<button
					class="w-fit max-w-full self-start select-none text-left"
					aria-label={$i18n.t('Toggle status history')}
					aria-expanded={showHistory}
					on:click={(event) => {
						notifyChatLayout(event.currentTarget, 200, !showHistory);
						showHistory = !showHistory;
					}}
				>
					<div class="flex min-w-0 w-full items-start gap-2">
						<StatusItem {status} expanded={showHistory} />
					</div>
				</button>
			{/if}

			{#if showHistory && hasExpandableHistory}
				<div class="flex flex-row select-text" transition:slide={{ duration: 200, easing: status?.action === 'sources_retrieved' ? sineInOut : quintOut }}>
					{#if visibleHistory.length}
						<div class="ml-[7px] min-w-0 w-full border-l border-[#dedede] dark:border-[#292929] px-4">
							{#each visibleHistory as status}
								<div class="flex min-w-0 items-stretch mb-1">
									<StatusItem {status} done={true} showQueries />
								</div>
							{/each}
						</div>
					{/if}
				</div>
			{/if}
		</div>
	{/if}
{/if}
