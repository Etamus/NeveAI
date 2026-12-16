<script lang="ts">
	import { getContext, tick } from 'svelte';
	import { toast } from 'svelte-sonner';
	import type { I18nStore } from '$lib/i18n';
	import Upload from '$lib/components/icons/Upload.svelte';
	import AttachmentRemoveButton from '$lib/components/common/AttachmentRemoveButton.svelte';
	import { attachmentProgressTip, progressLabel } from '$lib/utils/attachmentProgressTip';
	import AttachmentThumbnail from '$lib/components/common/AttachmentThumbnail.svelte';
	import { attachmentScroller } from '$lib/utils/attachmentScroll';
	import { imageModeSource } from '$lib/utils/imageModes';
	import { labelModel3dViews, model3dSides, model3dViewLabels, type Model3dSide } from '$lib/utils/model3dViews';

	const i18n = getContext<I18nStore>('i18n');
	export let files: any[] = [];
	export let uploadFiles: (selected: File[]) => Promise<void>;
	export let busy = false;
	export let disabled = false;
	let input: HTMLInputElement;
	let target = 0;
	let draggedIndex = -1;
	let targetSide: Model3dSide = 'front';
	$: labeled = labelModel3dViews(files);
	$: available = model3dSides.filter(side => !labeled.some(file => file.model3d_view === side));
	$: slots = [...labeled.map(file => file.model3d_view as Model3dSide), ...available.slice(0, 1)];

	function choose(index: number) {
		target = index;
		targetSide = slots[index];
		input.multiple = !files[index];
		input.click();
	}

	async function attach(selected: File[], index: number, side: Model3dSide) {
		if (busy || disabled || !selected.length) return;
		if (selected.some(file => !file.type.startsWith('image/'))) {
			toast.error($i18n.t('Este formato de anexo não é permitido neste modo.'));
			return;
		}
		const previous = labeled[index];
		const intendedSide = previous?.model3d_view ?? side;
		const capacity = previous ? 1 : model3dSides.length - files.length;
		if (selected.length > capacity) toast.error($i18n.t(capacity === 1 ? 'Este modo aceita até 1 imagem.' :
			'Este modo aceita até {{count}} imagens.', { count: model3dSides.length }));
		if (!capacity) return;
		target = index;
		busy = true;
		files = labeled.filter((_, i) => i !== index);
		const kept = [...files];
		const sides = [intendedSide, ...available.filter(side => side !== intendedSide)];
		const added: any[] = [];
		try {
			await tick();
			// Reserve angles before uploading: failure of one image must not shift the others.
			for (const [i, image] of selected.slice(0, capacity).entries()) {
				const before = files.length;
				await uploadFiles([image]);
				await tick();
				if (files.length > before) {
					const attachment = {...files[before], model3d_view: sides[i]};
					if ([...kept, ...added].some(item => (item.id || item.url) === (attachment.id || attachment.url))) {
						toast.error($i18n.t('Use a different image for each view.'));
						files = files.slice(0, before);
					} else {
						added.push(attachment);
						files = [...files.slice(0, before), attachment];
					}
					await tick();
				}
			}
		} catch (error) {
			toast.error(String(error));
		} finally {
			files = [...kept.slice(0, index), ...(added.length ? added : previous ? [previous] : []), ...kept.slice(index)];
			busy = false;
		}
	}

	export function append(selected: File[]) { return attach(selected, files.length, available[0]); }

	function drop(event: DragEvent, index: number) {
		if (busy || disabled) return;
		if (draggedIndex >= 0 && event.dataTransfer?.types.includes('application/neve-model3d-view')) {
			if (files[index]) {
				const from = draggedIndex;
				files = labeled.map((file, i) => i === index ? {...labeled[from], model3d_view: slots[index]} :
					i === from ? {...labeled[index], model3d_view: slots[from]} : file);
			} else files = labeled.map((file, i) => i === draggedIndex ? {...file, model3d_view:slots[index]} : file);
			draggedIndex = -1;
		} else void attach(Array.from(event.dataTransfer?.files ?? []), index, slots[index]);
	}
</script>

<input hidden type="file" accept="image/*" bind:this={input} on:change={() => {
	const selected = Array.from(input.files ?? []);
	input.value = '';
	void attach(selected, target, targetSide);
}} />
<div data-model3d-views class="image-swap-slots composer-attachment-strip image-role-attachments single-image-attachment mx-2 mt-2.5 mb-1 flex min-w-0 max-w-full items-start gap-2 overflow-x-auto overflow-y-hidden px-1 pt-1 pb-1" use:attachmentScroller>
	{#each slots as side, index (side)}
		{@const file = files[index]}
		{@const label = model3dViewLabels[side]}
		{@const pending = (busy && index === target) || file?.status === 'uploading'}
		{@const nextView = !file && files.length > 0}
		<!-- svelte-ignore a11y_no_static_element_interactions -->
		<div use:attachmentProgressTip={progressLabel(file, $i18n.t)} class="mesh-view group/attachment relative h-[62px] {nextView ? 'w-[84px]' : 'w-max min-w-[146px]'} shrink-0 rounded-md border border-dashed border-gray-300 dark:border-gray-700"
			on:dragover|preventDefault on:drop|preventDefault|stopPropagation={event => drop(event, index)}
			on:dragend={() => draggedIndex = -1}>
			<button type="button" data-image-slot={index === 0 ? 'base' : `reference-${index}`} data-model3d-view={index} data-mesh-side={side}
				class="flex h-full min-w-full items-center rounded-md {nextView ? 'justify-start gap-1.5 pl-3 pr-5' : 'gap-2 px-2'} text-left text-xs text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800"
				disabled={disabled || busy} aria-label={`${$i18n.t('Selecionar')}: ${$i18n.t(label)}`} on:click={() => choose(index)}>
				<span class:invisible={pending} class="slot-content grid {nextView ? 'size-5 -translate-x-[3px]' : 'size-10'} shrink-0 place-items-center overflow-hidden rounded text-gray-400">
					{#if file}
						<AttachmentThumbnail showLoadingSpinner={false} pending={file.status === 'uploading'} src={imageModeSource(file)} alt={$i18n.t(label)}
							draggable on:dragstart={event => { draggedIndex = index; event.dataTransfer?.setData('application/neve-model3d-view', String(index)); }} />
					{:else if nextView}<span class="text-lg leading-none" aria-hidden="true">+</span>
					{:else}<Upload className="size-4" />{/if}
				</span>
				<span class:invisible={pending} class="slot-content {nextView ? 'flex size-5 shrink-0 -translate-x-[3px] items-center justify-center' : ''} min-w-0 whitespace-nowrap">
					{#if nextView}<Upload className="size-4" />
					{:else}{$i18n.t(file ? label : 'Adicionar')}{/if}
				</span>
			</button>
			{#if file}<AttachmentRemoveButton framed topOffset="-top-0.5" disabled={disabled || busy}
				label={`${$i18n.t('Remove')} ${$i18n.t(label)}`} on:click={() => files = labeled.filter((_, i) => i !== index)} />{/if}
		</div>
	{/each}
</div>

<style>
	@media (hover: none) {
		.mesh-view :global([data-attachment-remove]) { visibility: visible; }
	}
</style>
