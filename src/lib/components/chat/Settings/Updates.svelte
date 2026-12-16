<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { getVersionUpdates, updateRequest } from '$lib/apis';
	import { settings, NEVEAI_VERSION } from '$lib/stores';
	import { versionUpdateStatus, getAvailableUpdateTargets } from '$lib/utils/updateAvailability';
	import { updateNotificationsEnabled } from '$lib/utils/updateToast';
	import Switch from '$lib/components/common/Switch.svelte';
	import Info from '$lib/components/icons/Info.svelte';
	import Check from '$lib/components/icons/Check.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import XCircle from '$lib/components/icons/XCircle.svelte';
	import { NEVEAI_BASE_URL } from '$lib/constants';
	import Download from '$lib/components/icons/ModelDownload.svelte';
	import { interfaceNotificationsEnabled } from '$lib/utils/toastPreferences';
	import type { I18nStore } from '$lib/i18n';
	const i18n = getContext<I18nStore>('i18n');
	export let saveSettings: Function;
	export let job: any = { status: 'idle' };
	let busy = false,
		refreshBusy = false,
		mounted = true,
		stateReady = false,
		installerOpened = false,
		operation = 0;
	$: status = $versionUpdateStatus;
	$: available = getAvailableUpdateTargets(status, $NEVEAI_VERSION);
	$: neveAvailable = available.some((value) => value.startsWith('NeveAI '));
	$: llamaAvailable = available.some((value) => value.startsWith('llama.cpp '));
	$: locked = ['downloading', 'ready', 'restarting', 'applying'].includes(job.status);
	$: receiveLlama = $settings?.receiveLlamaUpdates !== false;
	$: eligible = [
		...(neveAvailable ? ['neve'] : []),
		...(llamaAvailable && receiveLlama ? ['llama'] : [])
	];
	$: targets = job.targets || [];
	$: components = [
		{ id: 'neve', name: 'Neve', current: status?.current_tag || $NEVEAI_VERSION, latest: status?.latest_tag },
		{ id: 'llama', name: 'llama.cpp', current: status?.llama_cpp?.current_tag, latest: status?.llama_cpp?.latest_tag }
	];
	$: progressing = job.status === 'downloading' || job.status === 'applying';
	async function refresh() {
		if (refreshBusy || busy) return;
		refreshBusy = true;
		const revision = operation;
		try {
			const value = await updateRequest(localStorage.token, 'state');
			if (mounted && revision === operation) {
				if (value.status === 'completed' && job.status !== 'completed')
					void getVersionUpdates(localStorage.token).catch(() => {});
				job = value;
				stateReady = true;
			}
		} catch (error) {
			if (mounted && job.status !== 'restarting')
				job = { ...job, error: String(error.message || error) };
		} finally {
			refreshBusy = false;
		}
	}
	async function act(id: string) {
		const cancel = job.status === 'downloading' && targets.includes(id);
		const restart = job.status === 'ready' && id === 'restart';
		if (busy || !stateReady || (locked ? !cancel && !restart : id === 'all' ? eligible.length !== 2 : !eligible.includes(id))) return;
		busy = true;
		operation++;
		try {
			const value = await updateRequest(
				localStorage.token,
				cancel ? 'cancel' : restart ? 'restart' : 'download',
				restart ? undefined : id === 'all' ? eligible : [id], job.id
			);
			job = { ...job, ...value };
			installerOpened = value.installer_opened === true;
		} catch (error) {
			toast.error(String(error.message || error));
		} finally {
			busy = false;
		}
	}
	onMount(() => {
		mounted = true;
		void refresh();
		void getVersionUpdates(localStorage.token).catch(() => {});
		const timer = setInterval(() => {
			if (!stateReady || ['downloading', 'restarting', 'applying'].includes(job.status))
				void refresh();
		}, 1000);
		return () => {
			mounted = false;
			clearInterval(timer);
		};
	});
</script>

<div id="tab-updates" class="space-y-5 pt-2 text-sm text-gray-700 dark:text-gray-100">
	<section aria-labelledby="update-versions-heading">
		<div class="relative mb-3 flex items-start justify-between">
			<h3 id="update-versions-heading" class="text-sm font-medium">{$i18n.t('Installations')}</h3>
			{#if job.status === 'ready' || (eligible.length === 2 && !locked)}
				<button type="button" class="absolute right-0 top-1/2 -translate-y-1/2 rounded-md px-2 py-1 text-xs font-medium text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800" disabled={!stateReady || busy} on:click={() => act(job.status === 'ready' ? 'restart' : 'all')}>{$i18n.t(job.status === 'ready' ? 'Restart now' : job.mode === 'native-installer' ? 'Open installer' : 'Update all')}</button>
			{/if}
		</div>
		<div class="grid grid-cols-2 gap-2.5">
			{#each components as component (component.id)}
				{@const active = locked && targets.includes(component.id)}
				{@const availableHere = eligible.includes(component.id)}
				{@const version = (active && job.versions?.[component.id]) || ((active || availableHere) && component.latest) || component.current}
				{@const restart = active && job.status === 'ready'}
				{@const cancel = active && job.status === 'downloading'}
				{@const progress = job.components?.[component.id] ?? (targets.length === 1 ? job : {progress: 0})}
				{@const showProgress = active && progressing}
				{@const phase = active ? (restart ? 'Restart to apply changes' : job.status === 'restarting' ? 'Restarting...' : 'Software update') : component.id === 'llama' && !receiveLlama ? 'Updates disabled' : !status ? 'Checking for updates...' : availableHere ? 'New update available' : 'Up to date'}
				<article data-update-component={component.id} class="grid min-w-0 content-between gap-1 rounded-lg bg-gray-50/70 p-3 pb-4 dark:bg-gray-800/25">
					<header class="flex min-h-10 items-center gap-2">
							<span class="mr-1 size-5 shrink-0 place-items-center overflow-hidden {active && progressing ? 'hidden' : 'grid'}">
								<img src={NEVEAI_BASE_URL + '/static/' + (component.id === 'neve' ? 'logoselector.svg' : 'llama-cpp-symbol.svg')} alt="" class="size-full brightness-0 opacity-80 dark:invert" style:transform={component.id === 'neve' ? 'scale(1.8)' : undefined} />
							</span>
						<div class="min-w-0 flex-1">
							<h4 class="font-medium">{active && progressing ? $i18n.t('Updating {{component}}', { component: component.name }) : component.name}</h4>
							<p class:hidden={active && progressing} class="truncate text-xs text-gray-500 dark:text-gray-400">{version || '–'}</p>
						</div>
						{#if cancel || (!locked && availableHere)}
							<button type="button"
								class="update-action grid size-8 shrink-0 place-items-center rounded-lg text-gray-500 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800"
								aria-label={component.name + ': ' + $i18n.t(cancel ? 'Cancel' : job.mode === 'native-installer' ? 'Open installer' : 'Update now')}
								title={$i18n.t(cancel ? 'Cancel' : job.mode === 'native-installer' ? 'Open installer' : 'Update now')}
								disabled={!stateReady || busy}
								on:click={() => act(component.id)}>
								{#if cancel}<XCircle className="block size-5" />{:else}<Download className="block size-5" />{/if}
							</button>
						{/if}
					</header>
					<div class="flex flex-col justify-end text-xs text-gray-500 dark:text-gray-400">
						<div class:hidden={!showProgress}>
							{#if progress.indeterminate}
								<progress aria-label={component.name} max="100"></progress>
							{:else}
								<progress aria-label={component.name} max="100" value={progress.progress || 0}></progress>
							{/if}
						</div>
						<div class="flex items-baseline justify-between gap-1">
							<span data-update-phase class="inline-flex min-w-0 items-center gap-1.5 break-words {restart || phase === 'Up to date' ? 'font-medium text-gray-700 dark:text-gray-200' : ''}">
								{#if phase === 'Up to date'}<Check className="size-3.5 shrink-0" />{:else if phase === 'Updates disabled'}<XMark className="size-3.5 shrink-0" />{:else if phase === 'New update available'}<Info className="size-3.5 shrink-0" strokeWidth="1.75" />{/if}
								{$i18n.t((showProgress && progress.phase) || phase)}
							</span>
							{#if showProgress}<span class="shrink-0 tabular-nums">{progress.indeterminate ? `${((progress.bytes || 0) / 1048576).toFixed(1)} MB` : `${progress.progress || 0}%`}</span>{/if}
						</div>
					</div>
				</article>
			{/each}
		</div>
		{#if job.error}<p role="alert" class="mt-2 break-words text-xs text-red-600 dark:text-red-400">{job.error}</p>{/if}
		{#if installerOpened}
			<p role="status" class="mt-2 text-xs text-gray-600 dark:text-gray-300">{$i18n.t('Close Neve and confirm the update in the macOS installer.')}</p>
		{/if}
	</section>
	<div>
		<div class="flex w-full items-center justify-between gap-4 py-0.5">
			<span
				id="update-notifications-label"
				class={!interfaceNotificationsEnabled($settings) ? 'text-gray-400 dark:text-gray-600' : ''}
				>{$i18n.t('Notify about new updates')}</span
			>
			<div class="shrink-0 p-1">
				<Switch
					ariaLabelledbyId="update-notifications-label"
					state={updateNotificationsEnabled($settings)}
					disabled={!interfaceNotificationsEnabled($settings)}
					on:change={(event) => {
						if (interfaceNotificationsEnabled($settings))
							saveSettings({ showUpdateToast: event.detail });
					}}
				/>
			</div>
		</div>
		<div class="flex w-full items-center justify-between gap-4 py-0.5">
			<span id="llama-updates-label">{$i18n.t('Receive llama.cpp updates')}</span>
			<div class="shrink-0 p-1">
				<Switch
					ariaLabelledbyId="llama-updates-label"
					state={receiveLlama}
					disabled={!stateReady || locked || busy}
					on:change={(event) => saveSettings({ receiveLlamaUpdates: event.detail })}
				/>
			</div>
		</div>
	</div>
</div>

<style>
	article { container-type: inline-size; }
	header + div { min-height: calc(1lh + 14px); }
	@container (max-width: 12rem) {
		header { min-height: calc(2lh + 1rem); }
		header + div { min-height: calc(2lh + 14px); }
	}
	progress {
		display: block;
		width: 100%;
		height: 6px;
		margin-bottom: 8px;
		appearance: none;
		overflow: hidden;
		border: 0;
		border-radius: 999px;
		background: var(--color-gray-200);
		--fill: var(--color-blue-600);
	}
	:global(.dark) progress { background: var(--color-gray-700); --fill: var(--color-blue-500); }
	progress::-webkit-progress-bar { background: transparent; }
	progress::-webkit-progress-value { border-radius: inherit; background: var(--fill); }
	progress::-moz-progress-bar { border-radius: inherit; background: var(--fill); }
	progress:indeterminate {
		background-image: linear-gradient(90deg, transparent, var(--fill), transparent);
		background-size: 35% 100%;
		background-repeat: no-repeat;
		animation: update-transfer 1.35s ease-in-out infinite alternate;
	}
	@keyframes update-transfer { from { background-position: 0 0; } to { background-position: 100% 0; } }
	@media (prefers-reduced-motion: reduce) { progress:indeterminate { animation: none; } }
</style>
