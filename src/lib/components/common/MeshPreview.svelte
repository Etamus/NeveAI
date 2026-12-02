<script context="module" lang="ts">
	import type { Asset, ViewMode as MeshViewMode } from './meshRenderer';
	export type ViewMode = MeshViewMode;
	type Cached = { bytes: number; asset?: Asset; worker?: Worker; blob?: Blob; release: () => void };
	const idle = new Map<string, { entry: Cached; timer: ReturnType<typeof setTimeout> }>();
	const limit = 64 * 1024 * 1024;
	let bytes = 0;
	function take(key: string) {
		const item = idle.get(key);
		if (!item) return;
		clearTimeout(item.timer);
		idle.delete(key);
		bytes -= item.entry.bytes;
		return item.entry;
	}
	function retain(key: string, entry: Cached) {
		take(key)?.release();
		if (entry.bytes > limit) { entry.release(); return; }
		while (idle.size && (bytes + entry.bytes > limit || idle.size >= 2)) take(idle.keys().next().value!)?.release();
		bytes += entry.bytes;
		idle.set(key, {entry, timer: setTimeout(() => take(key)?.release(), 30000)});
	}
</script>

<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { NEVEAI_API_BASE_URL } from '$lib/constants';
	import type { I18nStore } from '$lib/i18n';
	import OrbitingSpheres from './OrbitingSpheres.svelte';
	import { DropdownMenu } from 'bits-ui';
	import { fly } from 'svelte/transition';
	import ChevronDown from '$lib/components/icons/ChevronDown.svelte';
	import CheckCircle from '$lib/components/icons/CheckCircle.svelte';

	export let id: string;
	export let waitForStillViewport = async (_signal: AbortSignal) => {};
	export let mode: ViewMode = 'textured';
	let viewOpen = false;
	const labels = { textured: 'Textured', solid: 'Solid surface', wire: 'Wireframe', normals: 'Surface normals', skeleton: 'Skeleton' };
	let hasSkeleton = false;
	let updateView: ((mode: ViewMode) => void) | undefined;
	$: updateView?.(mode);
	let surface: HTMLDivElement;
	export let backgroundRenderer = false;
	let error = false;
	let loading = true;
	const i18n = getContext<I18nStore>('i18n');

	onMount(() => {
		const controller = new AbortController();
		const {signal} = controller;
		const token = localStorage.token ?? '';
		const key = JSON.stringify([token, id]);
		const dpr = Math.min(window.devicePixelRatio, 1.75);
		let cleanupRenderer = () => {};
		let cleanupControls = () => {};
		function reset() {
			cleanupControls(); cleanupControls = () => {};
			cleanupRenderer(); cleanupRenderer = () => {};
			updateView = undefined;
			surface?.replaceChildren();
		}
		function makeCanvas() {
			const canvas = document.createElement('canvas');
			canvas.className = 'block size-full touch-none';
			canvas.setAttribute('aria-label', $i18n.t('3D preview'));
			surface.replaceChildren(canvas);
			return canvas;
		}
		async function read() {
			const response = await fetch(`${NEVEAI_API_BASE_URL}/files/${encodeURIComponent(id)}/content`, {
				signal, headers:{Authorization:`Bearer ${token}`}
			});
			if (!response.ok) throw new Error('GLB unavailable');
			return response.blob();
		}
		void (async () => {
			try {
				const [{ PerspectiveCamera, Vector3 }, {OrbitControls}] = await Promise.all([
					import('three'), import('three/addons/controls/OrbitControls.js')
				]);
				if (signal.aborted) return;
				type Frame = {width: number; height: number; position: number[]; quaternion: number[]};
				function bindControls(canvas: HTMLCanvasElement, info: {center:number[]; radius:number; hasSkeleton:boolean},
					draw: (frame: Frame) => void, setMode: (v:ViewMode) => void) {
					const {radius} = info;
					const camera = new PerspectiveCamera(38, 1, radius/100, radius*100);
					const center = new Vector3().fromArray(info.center);
					camera.position.copy(center).addScaledVector(new Vector3(.55,.33,1).normalize(),radius*3.6);
					const controls = new OrbitControls(camera,canvas);
					controls.target.copy(center);
					controls.minDistance = radius*.2;
					controls.maxDistance = radius*15;
					controls.update();
					hasSkeleton = info.hasSkeleton;
					let raf = 0;
					function requestFrame() {
						if (!raf) raf = requestAnimationFrame(() => {
							raf = 0;
							const width = canvas.clientWidth, height = canvas.clientHeight;
							if (!width || !height) return;
							camera.aspect = width/height;
							camera.updateProjectionMatrix();
							draw({width,height,position:camera.position.toArray(),quaternion:camera.quaternion.toArray()});
						});
					}
					const containWheel = (event: WheelEvent) => { event.preventDefault(); event.stopPropagation(); };
					canvas.addEventListener('wheel',containWheel,{passive:false});
					controls.addEventListener('change',requestFrame);
					const observer = new ResizeObserver(requestFrame);
					observer.observe(canvas);
					updateView = v => {setMode(v); requestFrame();};
					updateView(mode);
					cleanupControls = () => {
						cancelAnimationFrame(raf); observer.disconnect(); controls.dispose();
						canvas.removeEventListener('wheel',containWheel);
					};
				}
				if (backgroundRenderer && typeof Worker !== 'undefined' && HTMLCanvasElement.prototype.transferControlToOffscreen) {
					try {
						const workerKey = key + ':worker';
						const cached = take(workerKey);
						const cachedWorker = cached?.worker;
						cleanupRenderer = () => cachedWorker?.terminate();
						let source = cachedWorker ? undefined : cached?.blob ?? await read();
						const buffer = await source?.arrayBuffer();
						await waitForStillViewport(signal);
						if (signal.aborted) return;
						const worker = cachedWorker ?? new Worker(new URL('./meshRender.worker.ts',import.meta.url),{type:'module'});
						let cost: number | undefined;
						let reusable = false;
						let rejectOpen: (reason:Error) => void;
						const stopWaiting = () => rejectOpen?.(new Error('Closed'));
						cleanupRenderer = () => {
							worker.onmessage = worker.onerror = null;
							stopWaiting();
							if (reusable && cost !== undefined && cost <= limit) {
								worker.postMessage({type:'sleep'});
								retain(workerKey,{worker,bytes:cost,release:()=>worker.terminate()});
							} else {
								worker.terminate();
								// Large decoded textures may exceed the budget even when the GLB fits.
								if (reusable && source) retain(workerKey,{bytes:source.size,blob:source,release:()=>{}});
							}
						};
						const canvas = makeCanvas();
						const offscreen = canvas.transferControlToOffscreen();
						await new Promise<void>((resolve,reject) => {
							rejectOpen = reject;
							let drawing = false, pending: Frame | undefined;
							const draw = (frame: Frame) => {
								if (drawing) { pending = frame; return; }
								drawing = true;
								worker.postMessage({type:'frame',...frame});
							};
							const failed = () => { reusable = false; if (!loading) error = true; reject(new Error('Worker renderer unavailable')); };
							worker.onerror = failed;
							worker.onmessage = ({data}) => {
								if (data.type === 'failed') { failed(); return; }
								if (data.type === 'ready') {
									cost = data.bytes;
									if (data.bytes <= limit || (source && source.size > limit)) source = undefined;
									bindControls(canvas,data,draw,v=>worker.postMessage({type:'view',mode:v}));
								} else if (data.type === 'painted' && cost !== undefined) {
									drawing = false;
									if (pending) { const next = pending; pending = undefined; draw(next); }
									reusable = true;
									resolve();
								}
							};
							worker.postMessage({type:'open',canvas:offscreen,buffer,dpr},buffer?[offscreen,buffer]:[offscreen]);
						});
						if (!signal.aborted) loading = false;
						return;
					} catch (e) {
						if (signal.aborted) return;
						reset();
						if (e instanceof Error && e.message === 'GLB unavailable') throw e;
						// A browser may expose OffscreenCanvas without worker WebGL.
					}
				}
				const {decodeMesh,renderMesh} = await import('./meshRenderer');
				if (signal.aborted) return;
				const cached = take(key);
				let source = cached?.blob;
				let asset = cached?.asset;
				if (!asset) {
					source ??= await read();
					const buffer = await source.arrayBuffer();
					await waitForStillViewport(signal);
					if (signal.aborted) return;
					asset = await decodeMesh(buffer);
				}
				await waitForStillViewport(signal);
				if (signal.aborted) {asset.release(); return;}
				const loaded = asset;
				if (loaded.bytes <= limit || (source && source.size > limit)) source = undefined;
				cleanupRenderer = () => {
					if (source) {
						loaded.release();
						retain(key,{blob:source,bytes:source.size,release:()=>{}});
					} else retain(key,{asset:loaded,bytes:loaded.bytes,release:loaded.release});
				};
				const canvas = makeCanvas();
				const scene = renderMesh(canvas,loaded,dpr);
				const release = cleanupRenderer;
				cleanupRenderer = () => {scene.dispose(); release();};
				bindControls(canvas,scene,f=>{scene.frame(f.width,f.height,f.position,f.quaternion); loading = false;},v=>scene.view(v));
			} catch {
				if (!signal.aborted) {reset(); error = true; loading = false;}
			}
		})();
		return () => {controller.abort(); reset();};
	});
</script>

<div class="relative size-full">
	<div bind:this={surface} class="size-full"></div>
	{#if !loading && !error}
		<div class="absolute top-2 left-2">
			<DropdownMenu.Root bind:open={viewOpen} portal={null} preventScroll={false}>
				<DropdownMenu.Trigger data-mesh-view aria-label={`${$i18n.t('Display mode')}: ${$i18n.t(labels[mode])}`}
					class="flex items-center gap-1.5 rounded-full px-2.5 py-1.5 text-[0.79rem] font-normal text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800">
					{$i18n.t(labels[mode])}<ChevronDown className="size-3 shrink-0 transition-transform duration-150 {viewOpen ? 'rotate-180' : ''}" />
				</DropdownMenu.Trigger>
				<DropdownMenu.Content align="start" sideOffset={4} strategy="fixed" inTransition={fly} inTransitionConfig={{ y: -5, duration: 150 }} class="z-[10002] min-w-32 rounded-md border border-gray-100 bg-white p-1 text-sm shadow-md dark:border-gray-800 dark:bg-gray-850">
					<DropdownMenu.RadioGroup bind:value={mode}>
						{#each Object.entries(labels) as [value, name]}
							{#if value !== 'skeleton' || hasSkeleton}
								<DropdownMenu.RadioItem {value} class="flex cursor-pointer items-center justify-between gap-3 rounded-sm px-2.5 py-1.5 outline-none data-[highlighted]:bg-gray-100 dark:data-[highlighted]:bg-gray-800">
									{$i18n.t(name)}{#if value === mode}<CheckCircle className="size-4" />{/if}
								</DropdownMenu.RadioItem>
							{/if}
						{/each}
					</DropdownMenu.RadioGroup>
				</DropdownMenu.Content>
			</DropdownMenu.Root>
		</div>
	{/if}
	{#if loading || error}<div class="pointer-events-none absolute inset-0 grid place-items-center px-4 text-center text-sm text-gray-500" role="status">
		{#if error}{$i18n.t('Unable to open 3D preview')}{:else}
			<span class="sr-only">{$i18n.t('Loading...')}</span><OrbitingSpheres className="size-5" />
		{/if}
	</div>{/if}
</div>
