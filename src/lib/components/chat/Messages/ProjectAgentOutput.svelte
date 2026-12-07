<script lang="ts">
	import { NEVEAI_API_BASE_URL } from '$lib/constants';
	import { downloadChatFile } from '$lib/utils/chatFileSave';
	import type { ProjectOutputPart } from '$lib/utils/projectAgentOutput';

	export let parts: ProjectOutputPart[];

	const getFile = (id: string, signal?: AbortSignal) => fetch(`${NEVEAI_API_BASE_URL}/files/${id}/content`, {
		credentials: 'include', redirect: 'error', signal,
		headers: localStorage.token ? { authorization: `Bearer ${localStorage.token}` } : {}
	});

	function loadPng(node: HTMLImageElement, id: string) {
		const controller = new AbortController();
		let url = '';
		void (async () => {
			const res = await getFile(id, controller.signal);
			if (!res.ok || res.headers.get('content-type')?.split(';')[0] !== 'image/png') return;
			const blob = await res.blob();
			if (controller.signal.aborted) return;
			node.src = url = URL.createObjectURL(blob);
		})().catch(() => {}); // A missing optional preview must not hide the archive.
		return { destroy() { controller.abort(); if (url) URL.revokeObjectURL(url); } };
	}
</script>

<div data-project-agent-output class="whitespace-pre-wrap break-words">{#each parts as part}{#if part.fileId}<button type="button" class="text-start underline" on:click={() => downloadChatFile(part.text, () => getFile(part.fileId))}>{part.text}</button>{:else if part.previewId}{#key part.previewId}<img use:loadPng={part.previewId} alt={part.text} class="block h-auto max-w-full rounded-md" />{/key}{:else}{part.text}{/if}{/each}</div>
