<script lang="ts">
	import { getContext } from 'svelte';
	import type { I18nStore } from '$lib/i18n';
	const i18n = getContext<I18nStore>('i18n');

	export let content: any = '';
	const legacyEditFailure = 'Três tentativas sem concluir a correção. Correction not submitted. Inspect the relevant lines, edit and submit.';
	const editFailureLabel = 'The model inspected the file but did not return a correction after three attempts.';
	const oldUnconfirmedEdit = 'A correção não foi concluída em três tentativas. Os trechos analisados não confirmaram que a alteração corrige o comportamento relatado. Nenhuma edição foi devolvida.';
	const unconfirmedEditLabel = 'The correction was not completed. The evidence did not establish that the change fixes the reported behavior.';
</script>

<p role="status" class="mt-2 whitespace-pre-wrap break-words text-sm text-gray-500 dark:text-gray-400">
	{#if typeof content === 'string'}
		{content === legacyEditFailure ? $i18n.t(editFailureLabel) : content === oldUnconfirmedEdit ? $i18n.t(unconfirmedEditLabel) : content === 'Model not found' ? $i18n.t('Model not found') : content}
	{:else if typeof content === 'object' && content !== null}
		{content.error?.message ?? content.detail ?? content.message ?? JSON.stringify(content)}
	{:else}
		{JSON.stringify(content)}
	{/if}
</p>
