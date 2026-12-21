<script lang="ts">
	import { getContext, onMount } from 'svelte';
	import { getLatestLocalModelRuntimeEvent, LOCAL_MODEL_RUNTIME_EVENT, type LocalModelRuntimeEventDetail } from '$lib/apis/llamacpp';
	import { modelAvailability } from '$lib/stores/modelAvailability';
	import { localChatModelId } from '$lib/utils/chatIntegration';
	import ContextFileText from '$lib/components/icons/ContextFileText.svelte';
	import Skeleton from '../Skeleton.svelte';

	export let model;
	export let message;
	export let compacting = false;
	const i18n = getContext('i18n');
	let runtime = getLatestLocalModelRuntimeEvent();
	onMount(() => {
		const update = (event: Event) => runtime = (event as CustomEvent<LocalModelRuntimeEventDetail>).detail;
		window.addEventListener(LOCAL_MODEL_RUNTIME_EVENT, update);
		return () => window.removeEventListener(LOCAL_MODEL_RUNTIME_EVENT, update);
	});

	$: id = model?.info?.base_model_id || localChatModelId(model) ||
		(message.model?.startsWith('local/') ? message.model : null);
	$: filename = model?.llamacpp?.filename ?? (id ? id.replace(/^local\//, '') + '.gguf' : null);
	$: sameModel = id && runtime && (runtime.modelId === id || (filename && runtime.filename === filename));
	$: unloaded = id && $modelAvailability.known && !$modelAvailability.loaded_models.some(
		m => m.id === id || (filename && m.filename === filename)
	);
	// A successful load can precede the refreshed model list. Actual prompt
	// progress also supersedes a stale availability snapshot.
	$: justLoaded = sameModel && runtime?.action === 'load' && runtime.phase === 'success' &&
		runtime.timestamp >= $modelAvailability.receivedAt;
	$: loading = (sameModel && runtime?.action === 'load' && runtime.phase === 'start') ||
		(unloaded && !justLoaded && message.statusHistory?.at(-1)?.action !== 'context_check');
</script>

{#if !compacting && loading}
	<Skeleton size="sm" />
{:else}
	<div role="status" data-context-compacting={compacting || undefined}
		data-context-checking={!compacting || undefined} class="flex items-center gap-1.5 text-sm text-gray-500 dark:text-gray-400">
		<div class="grid size-[0.9375rem] shrink-0 place-items-center">
			<ContextFileText className="relative -top-px size-[0.9125rem]" />
		</div>
		<span class="shimmer">{compacting ? $i18n.t('Compacting context') : $i18n.t('Checking context')}</span>
	</div>
{/if}
