<script lang="ts">
	import { getContext, tick } from 'svelte';
	import { fly } from 'svelte/transition';
	import { DropdownMenu } from 'bits-ui';
	import tippy from 'tippy.js';
	import { ChevronDown, CodeXml, Image, PanelTop, Plus, X } from '@lucide/svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import type { I18nStore } from '$lib/i18n';
	import { artifactDisplayName, type ArtifactResult, type savedArtifactChoices } from '$lib/utils/artifactResults';
	import { artifactTabActionGap, artifactTabControlWidth, artifactTabGap, layoutArtifactTabs, type ArtifactTab } from '$lib/utils/artifacts/tabs';
	import { slowTooltipDelay } from '$lib/utils/tooltipTiming';

	const i18n = getContext<I18nStore>('i18n');
	export let tabs: ArtifactTab[];
	export let active: string | null;
	export let contents: ArtifactResult[];
	export let current: ArtifactResult | undefined;
	export let panel: HTMLElement | undefined;
	export let addMenuOpen = false;
	export let overflowMenuOpen = false;
	export let onOpen: (id: string, kind: ArtifactTab['kind']) => void;
	export let onSelect: (key: string) => void;
	export let onClose: (key: string) => void;
	export let onMove: (key: string, target: string, after: boolean) => void;
	export let saved: ReturnType<typeof savedArtifactChoices>;
	export let openSaved: (item: ReturnType<typeof savedArtifactChoices>[number]) => void;

	let width = 0;
	let strip: HTMLDivElement;
	$: open = new Set(tabs.map(tab => tab.key));
	$: availablePreviews = contents.filter(item => !open.has(`preview:${item.id}`));
	$: availableCode = current && !open.has(`code:${current.id}`) ? current : undefined;
	$: canAdd = !!(availableCode || availablePreviews.length || saved.length);
	$: if (!canAdd) addMenuOpen = false;
	$: layout = layoutArtifactTabs(tabs, active, width, canAdd);
	$: controlTipLayout = JSON.stringify([active, layout.tabWidth, layout.visible.map(tab => tab.key), layout.hidden.length, canAdd]);
	$: byId = new Map(contents.map(item => [item.id, item]));
	$: if (!layout.hidden.length) overflowMenuOpen = false;
	const menuClass = 'z-50 max-h-[min(22rem,60vh)] w-[min(216px,calc(100vw-16px))] overflow-y-auto select-none rounded-lg border border-black/[.07] bg-white p-1 shadow-lg dark:border-white/[.07] dark:bg-gray-850 dark:text-gray-100';
	const itemClass = 'flex w-full cursor-pointer items-center gap-2 rounded-md px-2.5 py-1.5 text-sm focus:outline-none data-[highlighted]:bg-black/5 dark:data-[highlighted]:bg-white/10';
	const triggerClass = 'tab-control grid shrink-0 place-items-center rounded-md text-gray-600 hover:bg-black/5 data-[state=open]:bg-black/5 dark:text-gray-300 dark:hover:bg-white/10 dark:data-[state=open]:bg-white/10';
	const codeName = (item: ArtifactResult) => item.generatedFile?.path ?? item.entry ?? item.filename;
	const name = (item: ArtifactResult, kind: ArtifactTab['kind']) => kind === 'preview' ? artifactDisplayName(item) : codeName(item);
	const icon = (item: ArtifactResult, kind: ArtifactTab['kind']) => kind === 'code' ? CodeXml : item.type === 'svg' ? Image : PanelTop;
	const nameTip = { delay: [slowTooltipDelay, 0] as [number, number], appendTo: () => panel ?? document.body };
	const controlTipDelay = 350;

	function controlTip(node: HTMLButtonElement, options: { text: string; blocked: boolean; reset: string }) {
		const tip = tippy(node, {
			content: options.text, trigger: 'manual', touch: false, allowHTML: false,
			theme: 'dark', arrow: false, placement: 'bottom', duration: [100, 0], offset: [0, 4],
			appendTo: () => panel ?? document.body
		});
		let timer: ReturnType<typeof setTimeout> | undefined;
		let point: { x: number; y: number };
		function hide() {
			clearTimeout(timer);
			timer = undefined;
			tip.hide();
		}
		function move(event: PointerEvent) {
			if (event.pointerType !== 'mouse' || event.buttons || options.blocked) return;
			point = { x: event.clientX, y: event.clientY };
			if (timer !== undefined || tip.state.isVisible) return;
			// Moving a button under a parked cursor can fire pointerenter, but is not a new hover.
			timer = setTimeout(() => {
				timer = undefined;
				if (!options.blocked && node.contains(document.elementFromPoint(point.x, point.y))) tip.show();
			}, controlTipDelay);
		}
		const listeners = new AbortController();
		const { signal } = listeners;
		node.addEventListener('pointermove', move, { signal });
		node.addEventListener('pointerleave', hide, { signal });
		node.addEventListener('pointerdown', hide, { signal });
		node.addEventListener('keydown', hide, { signal });
		window.addEventListener('blur', hide, { signal });
		return {
			update(next: typeof options) {
				if (next.blocked || next.reset !== options.reset) hide();
				if (next.text !== options.text) tip.setContent(next.text);
				options = next;
			},
			destroy() {
				listeners.abort();
				hide();
				tip.destroy();
			}
		};
	}

	let pointer: { id: number; key: string; x: number; y: number; dragging: boolean } | null = null;
	let drag: { key: string; from: number; to: number; offset: number } | null = null;
	let skipPointerClick = false;

	function startDrag(event: PointerEvent, tab: ArtifactTab) {
		if (event.button !== 0 || !event.isPrimary || pointer) return;
		skipPointerClick = false;
		if (layout.visible.length < 2) return;
		pointer = { id: event.pointerId, key: tab.key, x: event.clientX, y: event.clientY, dragging: false };
	}

	function moveDrag(event: PointerEvent) {
		if (!pointer || pointer.id !== event.pointerId) return;
		const from = layout.visible.findIndex(tab => tab.key === pointer?.key);
		if (from < 0) return;
		const delta = event.clientX - pointer.x;
		if (!pointer.dragging) {
			if (Math.abs(delta) < 6 || Math.abs(event.clientY - pointer.y) > Math.abs(delta)) return;
			pointer.dragging = true;
			strip.setPointerCapture(event.pointerId);
		}
		if (event.cancelable) event.preventDefault();
		const step = layout.tabWidth + artifactTabGap;
		const offset = Math.max(-from * step, Math.min(delta, (layout.visible.length - 1 - from) * step));
		drag = { key: pointer.key, from, to: from + Math.round(offset / step), offset };
	}

	async function finishDrag(event: PointerEvent, commit: boolean) {
		if (!pointer || pointer.id !== event.pointerId) return;
		const gesture = pointer;
		const last = drag;
		pointer = null;
		drag = null;
		if (!gesture.dragging) return;
		skipPointerClick = true;
		if (strip.hasPointerCapture(event.pointerId)) strip.releasePointerCapture(event.pointerId);
		const tabsInStrip = () => [...strip.querySelectorAll<HTMLElement>('[data-artifact-tab-key]')];
		const motion = !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
		const starts = motion ? new Map(tabsInStrip().map(node => [node.dataset.artifactTabKey, node.getBoundingClientRect().left])) : null;
		if (commit && last && last.from !== last.to && layout.visible[last.to]) {
			onMove(last.key, layout.visible[last.to].key, last.to > last.from);
		}
		if (!starts) return;
		await tick();
		if (!strip?.isConnected || pointer) return;
		for (const node of tabsInStrip()) {
			const before = starts.get(node.dataset.artifactTabKey);
			if (before === undefined) continue;
			const shift = before - node.getBoundingClientRect().left;
			if (Math.abs(shift) > .5) {
				node.animate([{ transform: `translateX(${shift}px)` }, { transform: 'none' }], { duration: 150, easing: 'ease-out' });
			}
		}
	}

	function tabShift(index: number, drag: { from: number; to: number; offset: number } | null, width: number) {
		if (!drag) return 0;
		if (drag.from === index) return drag.offset;
		if (index > drag.from && index <= drag.to) return -(width + artifactTabGap);
		if (index < drag.from && index >= drag.to) return width + artifactTabGap;
		return 0;
	}

	function clickTab(event: MouseEvent, key: string) {
		if (event.detail === 0 || !skipPointerClick) onSelect(key);
		skipPointerClick = false;
	}

	async function focusActive() {
		await tick();
		(strip?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]') ??
			strip?.querySelector<HTMLElement>('[data-artifact-menu]'))?.focus();
	}

	function tabKey(event: KeyboardEvent, tab: ArtifactTab) {
		const idx = tabs.indexOf(tab);
		if (event.altKey && ['ArrowLeft', 'ArrowRight'].includes(event.key)) {
			event.preventDefault();
			const after = event.key === 'ArrowRight';
			const neighbor = tabs[idx + (after ? 1 : -1)];
			if (neighbor) onMove(tab.key, neighbor.key, after);
			return;
		}
		const next = event.key === 'ArrowRight' ? tabs[(idx + 1) % tabs.length]
			: event.key === 'ArrowLeft' ? tabs[(idx + tabs.length - 1) % tabs.length]
			: event.key === 'Home' ? tabs[0] : event.key === 'End' ? tabs.at(-1) : undefined;
		if (!next && event.key !== 'Delete') return;
		event.preventDefault();
		if (next) onSelect(next.key);
		else onClose(tab.key);
		void focusActive();
	}
</script>

<svelte:window on:pointermove={moveDrag} on:pointerup={(event) => finishDrag(event, true)} on:pointercancel={(event) => finishDrag(event, false)} />

{#snippet label(text: string)}
	<Tooltip as="span" content={text} className="block min-w-0 flex-1 truncate" touch={false} allowHTML={false} tippyOptions={nameTip}>{text}</Tooltip>
{/snippet}

<div bind:this={strip} bind:clientWidth={width} class="flex min-w-0 flex-1 items-center"
	style:--tab-gap={`${artifactTabGap}px`} style:--tab-control={`${artifactTabControlWidth}px`} style:gap="var(--tab-gap)"
	style:--tab-action-extra={`${artifactTabActionGap - artifactTabGap}px`}
	data-artifact-tab-strip data-dragging={!!drag}>
	{#if layout.visible.length}
		<div role="tablist" aria-label={$i18n.t('Artifacts')} class="flex min-w-0 flex-none items-center" style:gap="var(--tab-gap)">
			{#each layout.visible as tab, index (tab.key)}
				{@const item = byId.get(tab.artifactId)}
				{#if item}
					<div
						class="artifact-tab relative box-border flex h-8 shrink-0 items-center overflow-hidden rounded-lg {tab.key === active
							? 'bg-black/5 text-gray-900 dark:bg-white/[.08] dark:text-gray-100'
							: 'text-gray-700 hover:bg-black/5 dark:text-gray-300 dark:hover:bg-white/[.06]'}"
						style:width={`${layout.tabWidth}px`}
						style:transform={drag ? `translateX(${tabShift(index, drag, layout.tabWidth)}px)` : undefined}
						data-artifact-tab-kind={tab.kind}
						data-artifact-tab-key={tab.key}
						data-drag-origin={drag?.key === tab.key || undefined}
					>
						<button
							type="button" role="tab" aria-selected={tab.key === active}
							aria-label={`${$i18n.t(tab.kind === 'preview' ? 'Preview' : 'Code')}: ${name(item, tab.kind)}`}
							tabindex={tab.key === active ? 0 : -1}
							class="tab-label flex h-full min-w-0 flex-1 items-center gap-1.5 pl-2 pr-[5px] text-left text-xs"
							on:pointerdown={(event) => startDrag(event, tab)}
							on:click={(event) => clickTab(event, tab.key)} on:keydown={(event) => tabKey(event, tab)}
						>
							<svelte:component this={icon(item, tab.kind)} size={15} strokeWidth={1.7} class="shrink-0" />
							{@render label(name(item, tab.kind))}
						</button>
						<button
							type="button"
							aria-label={`${$i18n.t('Close tab')}: ${name(item, tab.kind)}`}
							class="tab-close mr-[8px] grid size-[25px] shrink-0 place-items-center rounded hover:bg-black/10 dark:hover:bg-white/10"
							on:click={() => { onClose(tab.key); void focusActive(); }}
						><X size={17} strokeWidth={1.7} /></button>
					</div>
				{/if}
			{/each}
		</div>
	{/if}

	{#if layout.hidden.length}
		<DropdownMenu.Root bind:open={overflowMenuOpen} closeOnItemClick={false} onOpenChange={(open) => { if (open) addMenuOpen = false; }} portal={panel}>
			<DropdownMenu.Trigger asChild let:builder>
				<button type="button" {...builder} use:builder.action data-artifact-overflow class={triggerClass}
					aria-label={$i18n.t('More tabs')}
					use:controlTip={{ text: $i18n.t('More tabs'), blocked: addMenuOpen || overflowMenuOpen, reset: controlTipLayout }}>
					<ChevronDown size={18} strokeWidth={1.7} />
				</button>
			</DropdownMenu.Trigger>
			<DropdownMenu.Content align="end" strategy="fixed" collisionBoundary={panel} sideOffset={6} inTransition={fly} inTransitionConfig={{ y: -3, duration: 100 }} class={menuClass}>
				{#each layout.hidden as tab (tab.key)}
					{@const item = byId.get(tab.artifactId)}
					{#if item}
						<div class="overflow-row relative" role="presentation">
							<DropdownMenu.Item data-artifact-menu-kind={tab.kind} class={itemClass + ' pr-9'} on:click={() => { onSelect(tab.key); void focusActive(); }}
								on:keydown={(event) => { if (event.key === 'Delete') { event.preventDefault(); onClose(tab.key); } }}>
								<svelte:component this={icon(item, tab.kind)} size={15} strokeWidth={1.7} class="shrink-0" />
								{@render label(name(item, tab.kind))}
							</DropdownMenu.Item>
							<button type="button" tabindex="-1" class="tab-close absolute right-1.5 top-1/2 grid size-[22px] -translate-y-1/2 place-items-center rounded hover:bg-black/10 dark:hover:bg-white/10"
								aria-label={`${$i18n.t('Close tab')}: ${name(item, tab.kind)}`}
								on:click={() => onClose(tab.key)}><X size={15} strokeWidth={1.7} /></button>
						</div>
					{/if}
				{/each}
			</DropdownMenu.Content>
		</DropdownMenu.Root>
	{/if}

	{#if canAdd}
	<DropdownMenu.Root bind:open={addMenuOpen} closeOnItemClick={false} onOpenChange={(open) => { if (open) overflowMenuOpen = false; }} portal={panel}>
		<DropdownMenu.Trigger asChild let:builder>
			<button type="button" {...builder} use:builder.action data-artifact-menu class={triggerClass}
				aria-label={$i18n.t('New tab')}
				use:controlTip={{ text: $i18n.t('New tab'), blocked: addMenuOpen || overflowMenuOpen, reset: controlTipLayout }}>
				<Plus size={20} strokeWidth={1.7} />
			</button>
		</DropdownMenu.Trigger>
		<DropdownMenu.Content align="start" strategy="fixed" collisionBoundary={panel} sideOffset={6} inTransition={fly} inTransitionConfig={{ y: -3, duration: 100 }} class={menuClass}>
			{#if availableCode}
				{@const item = availableCode}
				<DropdownMenu.Item data-artifact-menu-kind="code" class={itemClass} on:click={() => { onOpen(item.id, 'code'); void focusActive(); }}>
					<CodeXml size={15} strokeWidth={1.7} class="shrink-0" />
					{@render label(codeName(item))}
				</DropdownMenu.Item>
				{#if availablePreviews.length || saved.length}<DropdownMenu.Separator class="mx-1 my-1 border-t border-black/[.07] dark:border-white/[.07]" />{/if}
			{/if}
			{#each availablePreviews as item (item.id)}
				<DropdownMenu.Item data-artifact-menu-kind="preview" class={itemClass} on:click={() => { onOpen(item.id, 'preview'); void focusActive(); }}>
					<svelte:component this={icon(item, 'preview')} size={15} strokeWidth={1.7} class="shrink-0" />
					{@render label(artifactDisplayName(item))}
				</DropdownMenu.Item>
			{/each}
			{#each saved as item (item.id)}
				{#if !byId.has(item.id)}
					<DropdownMenu.Item data-artifact-menu-kind="preview" class={itemClass} on:click={() => openSaved(item)}>
						<PanelTop size={15} strokeWidth={1.7} class="shrink-0" />
						{@render label(item.name)}
					</DropdownMenu.Item>
				{/if}
			{/each}
		</DropdownMenu.Content>
	</DropdownMenu.Root>
	{/if}
</div>

<style>
	:global(button.tab-control) { width: var(--tab-control); height: var(--tab-control); }
	[data-artifact-tab-strip] :global([role='tablist'] + button.tab-control) { margin-inline-start: var(--tab-action-extra); }
	.tab-label { touch-action: pan-y; user-select: none; }
	[data-dragging='true'], [data-dragging='true'] :global(*) { cursor: grabbing; }
	.artifact-tab[data-drag-origin] {
		z-index: 1;
		background: var(--color-gray-100);
		box-shadow: 0 2px 6px rgb(0 0 0 / .12);
	}
	:global(.dark) .artifact-tab[data-drag-origin] { background: var(--color-gray-800); }
	@media (prefers-reduced-motion: no-preference) {
		[data-dragging='true'] .artifact-tab:not([data-drag-origin]) { transition: transform 150ms ease-out; }
	}
	@media (hover: hover) {
		.tab-close { opacity: 0; pointer-events: none; }
		:is(.artifact-tab, .overflow-row):is(:hover, :has(:focus-visible)) .tab-close {
			opacity: 1;
			pointer-events: auto;
		}
	}
</style>
