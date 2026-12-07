<script context="module" lang="ts">
	let active = 0;
	const pending = new Set<() => void>();
	function enqueue(start: () => Promise<void>) {
		const run = () => {
			pending.delete(run);
			active++;
			void start().finally(() => {
				active--;
				pending.values().next().value?.();
			});
		};
		if (active < 2) run();
		else pending.add(run);
		return () => pending.delete(run);
	}
</script>

<script lang="ts">
	import { onMount } from 'svelte';
	import Cube from '$lib/components/icons/Cube.svelte';
	import CodeBracket from '$lib/components/icons/CodeBracket.svelte';
	import { NEVEAI_API_BASE_URL } from '$lib/constants';
	import { knownLibraryPosterKey, loadLibraryArtifactPoster, type LibraryFile } from '$lib/utils/libraryArtifacts';
	import { rememberPoster, warmPoster, watchPoster } from '$lib/utils/libraryPosterImages';

	export let file: LibraryFile;
	export let userId: string;
	let element: HTMLDivElement;
	const meshKey = JSON.stringify([userId, file.id, file.updated_at ?? file.created_at]);
	const posterId = file.artifactSource ? knownLibraryPosterKey(userId, file) : meshKey;
	let src = (posterId && warmPoster(posterId)?.url) ?? '';
	onMount(() => {
		if (src && !file.artifactSource) return;
		let unwatch: (() => void) | undefined;
		const watch = (id: string) => { unwatch ??= watchPoster(id, url => src = url); };
		if (posterId) watch(posterId);
		const controller = new AbortController();
		const { signal } = controller;
		let dequeue: (() => void) | undefined;
		let observer: IntersectionObserver | undefined;
		const load = async () => {
			try {
				if (file.artifactSource) {
					await loadLibraryArtifactPoster(userId, file, signal, watch);
					return;
				}
				const blob = await (await import('$lib/utils/meshPoster')).getMeshPoster(
						`${NEVEAI_API_BASE_URL}/files/${encodeURIComponent(file.id)}/content?v=${file.updated_at ?? file.created_at ?? ''}`, signal);
				if (!signal.aborted) await rememberPoster(meshKey, blob, 'stored', signal);
			} catch { /* A missing preview must not prevent opening the item. */ }
		};
		if (typeof IntersectionObserver === 'undefined') dequeue = enqueue(load);
		else {
			observer = new IntersectionObserver(([entry]) => {
				if (signal.aborted) return;
				if (entry.isIntersecting && !dequeue) dequeue = enqueue(async () => {
					observer?.disconnect();
					await load();
				});
				else if (!entry.isIntersecting) { dequeue?.(); dequeue = undefined; }
			}, { root: element.closest('main'), rootMargin: '160px' });
			observer.observe(element);
		}
		return () => {
			controller.abort();
			unwatch?.();
			dequeue?.();
			observer?.disconnect();
		};
	});
</script>

<div bind:this={element} class="relative grid size-full min-h-0 min-w-0 place-items-center overflow-hidden">
	{#if src}<img {src} alt="" class="absolute inset-0 size-full {file.artifactSource ? 'object-cover object-top' : 'object-contain'}" />
	{:else if file.artifactSource}<CodeBracket className="size-12 text-gray-500" />
	{:else}<Cube className="size-12 text-gray-500" />{/if}
</div>
