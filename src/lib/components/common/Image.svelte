<script lang="ts">
	import { NEVEAI_BASE_URL } from '$lib/constants';

	import { settings } from '$lib/stores';
	import ImagePreview from './ImagePreview.svelte';
	import XMark from '$lib/components/icons/XMark.svelte';
	import AttachmentThumbnail from './AttachmentThumbnail.svelte';
	import { getContext, onDestroy } from 'svelte';
	import { acquireInlineImageDisplay } from '$lib/utils/inlineImageDisplay';

	export let src = '';
	export let alt = '';
	export let deferLoading = false;
	export let attachmentLoading = false;
	export let showLoadingSpinner = true;

	export let className = ` w-full ${($settings?.highContrastMode ?? false) ? '' : 'outline-hidden focus:outline-hidden'}`;
	export let containerClassName = 'w-fit';

	export let imageClassName = 'rounded-lg';

	export let dismissible = false;
	export let onDismiss = () => {};

	const i18n = getContext('i18n');

	let _src = '';
	let previousSource: string | undefined;
	let releaseSource = () => {};
	$: if (src !== previousSource) {
		releaseSource();
		previousSource = src;
		const source = acquireInlineImageDisplay(src.startsWith('/') ? `${NEVEAI_BASE_URL}${src}` : src);
		_src = source.url;
		releaseSource = source.release;
	}
	onDestroy(() => releaseSource());

	let showImagePreview = false;
</script>

<ImagePreview bind:show={showImagePreview} src={_src} originalSrc={src} {alt} />

<div class="relative group flex items-center {containerClassName}">
	<button
		class={className}
		on:click={() => {
			showImagePreview = true;
		}}
		aria-label={$i18n.t('Show image preview')}
		type="button"
	>
		{#if attachmentLoading}<AttachmentThumbnail {showLoadingSpinner} src={_src} {alt} className={imageClassName} loadingBackground={true} />
		{:else}<img src={_src} loading={deferLoading ? 'lazy' : 'eager'} data-chat-image-sized={deferLoading ? '' : undefined} {alt} class={imageClassName} draggable="false" data-cy="image" />{/if}
	</button>

	{#if dismissible}
		<div class=" absolute -top-1 -right-1">
			<button
				aria-label={$i18n.t('Remove image')}
				class=" bg-white text-black border border-white rounded-full group-hover:visible invisible transition"
				type="button"
				on:click={() => {
					onDismiss();
				}}
			>
				<XMark className={'size-4'} />
			</button>
		</div>
	{/if}
</div>
