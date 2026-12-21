<script lang="ts">
	import { onMount, onDestroy, createEventDispatcher } from 'svelte';
	import { copyToClipboard } from '$lib/utils';
	import CopyButton from '$lib/components/common/CopyButton.svelte';
	import { artifactAssetBase } from '$lib/utils/artifacts/assets';
	import { artifactPanelActive } from '$lib/stores';
	import { ArtifactCompiler } from '$lib/utils/artifacts/compiler';
	import type { ArtifactResult } from '$lib/utils/artifactResults';
	import type { PreviewPacket } from '$lib/utils/artifacts/types';
	import { getRenderedPoster, storeRenderedPoster } from '$lib/utils/artifacts/poster';
	import { artifactPoster } from '$lib/utils/libraryArtifacts';

	export let artifact: ArtifactResult;
	export let requestedCode: string | null = null;
	export let running: boolean | undefined = undefined;
	export let iframeElement: HTMLIFrameElement = undefined;
	export let allowForms = false;
	export let selected = true;
	export let manageAudio = false;
	const dispatch = createEventDispatcher();
	let mounted = false;
	let active = false;
	let channel: MessageChannel;
	let connected = false;
	let compiler: ArtifactCompiler;
	let compiling = false;
	let pending = false;
	let timer: ReturnType<typeof setTimeout>;
	let packet: PreviewPacket | null = null;
	let error = '';
	let page: string | undefined;
	let session = '';
	let generation = 0;
	let lastRequestedCode: string | null | undefined;
	let srcdoc = '';
	let painted = false;
	let posterTarget: ArtifactResult | null = null;
	let posterStamp = 0;
	let posterTimer: ReturnType<typeof setTimeout>;
	function schedulePoster() {
		const target = artifact;
		if (target.live || posterTarget === target || page && page !== target.entry) return;
		posterTarget = target;
		clearTimeout(posterTimer);
		const stamp = ++posterStamp;
		posterTimer = setTimeout(async () => {
			if (!mounted || !active || artifact !== target || await getRenderedPoster(target)) return;
			if (mounted && active && artifact === target) channel.port1.postMessage({type:'poster', stamp});
		}, 350);
	}

	function connect() {
		channel?.port1.close();
		connected = false;
		const connection = new MessageChannel();
		channel = connection;
		const source = artifact;
		channel.port1.onmessage = ({ data }) => {
			if (!mounted || connection !== channel || session !== source.id) return;
			if (data.type === 'preview-pointerdown' && active) dispatch('interact');
			if (data.type === 'painted') painted = true;
			if (data.type === 'applied') { painted = true; schedulePoster(); }
			if (data.type === 'poster' && data.stamp === posterStamp && artifact === posterTarget && typeof data.html === 'string' && data.html.length < 650_000) {
				const svg = artifactPoster({...artifact, content:data.html});
				if (svg) void storeRenderedPoster(artifact, new Blob([svg],{type:'image/svg+xml'}));
			}
			if (data.type === 'ready') {
				connected = true;
				if (manageAudio) channel.port1.postMessage({ type: 'audio-focus', active });
				channel.port1.postMessage({
					type: 'live',
					value: active && (running ?? artifact.live === true)
				});
				send();
			}
			if (data.type === 'error' && typeof data.message === 'string') error = data.message.slice(0, 8192);
			if (
				data.type === 'navigate' &&
				artifact.files?.some((file) => file.path === data.path && file.language === 'html')
			) {
				page = data.path;
				schedule(artifact);
			}
		};
		channel.port1.start();
		iframeElement.contentWindow?.postMessage({ type: 'neve-preview-connect' }, '*', [
			channel.port2
		]);
	}
	function send() {
		if (!active || !connected || !packet) return;
		channel.port1.postMessage({ type: 'page', path: page ?? artifact.entry ?? 'index.html' });
		channel.port1.postMessage({
			type: 'update',
			packet: { ...packet, live: running ?? artifact.live === true }
		});
	}
	function sendLive(isRunning = running) {
		if (connected) channel.port1.postMessage({ type: 'live', value: active && (isRunning ?? artifact.live === true) });
	}
	function schedule(value: ArtifactResult, code = requestedCode) {
		if (!mounted || !active) {
			pending = true;
			return;
		}
		if (session !== value.id) {
			session = value.id;
			painted = false;
			lastRequestedCode = undefined;
			page = undefined;
			packet = null;
			error = '';
			connected = false;
			compiler?.destroy();
			compiler = new ArtifactCompiler('preview');
			generation++;
			const assets = artifactAssetBase();
			srcdoc = `<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer"><script>window.__neveAssets=${JSON.stringify(assets)};window.__neveManageAudio=${manageAudio}<\/script><script src="${assets}/frame.js"><\/script></head><body></body></html>`;
		}
		if (lastRequestedCode !== code) {
			page = code
				? value.files?.find((file) => file.language === 'html' && file.content.includes(code))?.path
				: undefined;
			lastRequestedCode = code;
		}
		compiler ??= new ArtifactCompiler('preview');
		pending = true;
		if (!compiling && !timer) timer = setTimeout(update, packet && value.live ? 120 : 0);
	}
	async function update() {
		timer = null;
		if (!mounted || !active || compiling) return;
		pending = false;
		compiling = true;
		const revision = generation;
		const current = artifact;
		try {
			const result = await compiler.compile(current, page);
			if (mounted && active && revision === generation) {
				// Redelivering identical code does not rerun it in the frame.
				if (packet?.js !== result.js ||
					packet?.html !== result.html || packet?.css !== result.css) {
					error = '';
				}
				packet = result;
				send();
			}
		} catch (cause) {
			// An unfinished expression must not replace the last executable preview.
			if (mounted && active && revision === generation && !current.live) {
				error = String(cause.message ?? cause).slice(0, 8192);
			}
		} finally {
			compiling = false;
			if (mounted && active && pending) timer = setTimeout(update, 120);
		}
	}
	function setActivity(value: boolean) {
		if (active === value) return;
		active = value;
		if (connected) {
			if (manageAudio) channel.port1.postMessage({ type: 'audio-focus', active });
			sendLive();
		}
		if (!active) {
			clearTimeout(timer);
			timer = null;
			pending ||= compiling;
			generation++;
			compiler?.destroy();
			compiler = null;
		} else if (pending || !packet) {
			schedule(artifact);
		}
	}
	$: setActivity(mounted && selected && $artifactPanelActive);
	$: schedule(artifact, requestedCode);
	$: sendLive(running ?? artifact.live === true);
	onMount(() => {
		mounted = true;
		setActivity(selected && $artifactPanelActive);
	});
	onDestroy(() => {
		mounted = false;
		clearTimeout(posterTimer);
		clearTimeout(timer);
		compiler?.destroy();
		channel?.port1.close();
	});
</script>

<div class="relative h-full w-full overflow-hidden" data-artifact-preview>
	{#key session}
		<iframe
			bind:this={iframeElement}
			title="Content"
			{srcdoc}
			on:load={connect}
			class="h-full w-full border-0 bg-white transition-opacity duration-150 motion-reduce:transition-none"
			style:opacity={painted ? 1 : 0}
			sandbox="allow-scripts allow-downloads allow-pointer-lock{allowForms ? ' allow-forms' : ''}"
			referrerpolicy="no-referrer"
		></iframe>
	{/key}
	{#if error}
		<div
			role="status"
			class="absolute bottom-3 left-3 right-3 max-h-24 overflow-auto rounded-lg bg-white/95 px-3 py-2 text-xs text-red-700 dark:bg-gray-900/95 dark:text-red-300"
		>
			<p class="break-words whitespace-pre-wrap">{error}</p>
			<CopyButton labeled tooltip={false} icon="copy" iconClass="size-3.5" stopMouseDown scope={error}
				className="mt-1 flex w-fit items-center gap-1.5 rounded-md px-2 py-1 font-medium text-gray-700 dark:text-gray-200 hover:bg-black/5 dark:hover:bg-white/10 focus-visible:outline focus-visible:outline-1"
				write={() => copyToClipboard(error)} />
		</div>
	{/if}
</div>
