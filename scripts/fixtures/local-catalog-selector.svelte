<script lang="ts">
	import '/src/tailwind.css';
	import '/src/app.css';
	import { onMount, setContext } from 'svelte';
	import { writable } from 'svelte/store';
	import { models, tools, user } from '$lib/stores';
	import { getModels } from '$lib/apis';
	import ModelSelector from '$lib/components/chat/ModelSelector.svelte';
	import UnifiedModels from '$lib/components/chat/UnifiedModels.svelte';

	setContext('i18n', writable({ language: 'en-US', t: (s: string) => s }));
	let selectedModels: string[] = [];
	let ready = false;
	let admin = false;
	onMount(async () => {
		localStorage.token = 'catalog-fixture';
		user.set({ id: 'fixture', role: 'admin' } as any);
		tools.set([]);
		const initial = await getModels(localStorage.token);
		models.set(initial);
		selectedModels = [initial[0]?.id ?? ''];
		ready = true;
	});
</script>

{#if ready}
	<button id="fixture-view" on:click={() => admin = !admin}>Switch view</button>
	<output id="fixture-selection">{selectedModels[0]}</output>
	{#if admin}
		<UnifiedModels show />
	{:else}
		<ModelSelector bind:selectedModels />
	{/if}
{/if}
