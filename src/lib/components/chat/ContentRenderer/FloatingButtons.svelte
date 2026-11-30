<script lang="ts">
	import { toast } from 'svelte-sonner';

	import { getContext, tick, onDestroy } from 'svelte';
	const i18n = getContext('i18n');
	const prepareModel = getContext<((modelId: string) => Promise<{params: Record<string, unknown>} | null>) | undefined>('prepare-text-model');

	import { chatCompletion } from '$lib/apis/openai';
	import { getSelectionActionLabel, getSelectionActionParams } from '$lib/utils/selectionActions';
	import { createSelectionActionStream, formatSelectionActionResponse } from '$lib/utils/selectionActionResponse';
	import { removeReasoningControlTokens } from '$lib/utils';

	import Markdown from '../Messages/Markdown.svelte';
	import Skeleton from '../Messages/Skeleton.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';
	import AddFile from '$lib/components/icons/AddFile.svelte';
	import { chatId, models, socket } from '$lib/stores';

	export let id = '';
	export let messageId = '';

	export let model = null;
	export let messages = [];
	export let actions = [];
	export let onAdd = (e) => {};

	let floatingInput = false;
	let selectedAction = null;

	let selectedText = '';
	let floatingInputValue = '';

	let content = '';
	let chatContent = '';
	let responseContent = null;
	let responseReasoning = '';
	$: responseMarkdown = formatSelectionActionResponse(responseContent ?? '', responseReasoning, responseDone);
	let responseDone = false;
	let controller = null;
	let requestVersion = 0;
	let responseError = '';
	let responseModel = null;
	let responseContainer: HTMLDivElement;
	const portal = (node: HTMLElement) => {
		document.body.appendChild(node);
		return { destroy: () => node.remove() };
	};

	$: availableActions = actions.filter((action) => action.id !== 'explain');
	$: toolbarActions = availableActions.length ? availableActions : [{
		id: 'ask', label: 'Ask Neve', prompt: '{{SELECTED_CONTENT}}\n\n\n{{INPUT_CONTENT}}'
	}];

	const autoScroll = async () => {
		if (responseContainer) {
			responseContainer.scrollTop = responseContainer.scrollHeight;
		}
	};

	const actionHandler = async (actionId) => {
		if (controller && !responseDone) return;
		if (!model) {
			toast.error($i18n.t('Model not selected'));
			return;
		}

		let selectedContent = selectedText
			.split('\n')
			.map((line) => `> ${line}`)
			.join('\n');

		let selectedAction = toolbarActions.find((action) => action.id === actionId);
		if (!selectedAction) {
			toast.error($i18n.t('Action not found'));
			return;
		}
		if (selectedAction.prompt?.includes('{{INPUT_CONTENT}}') && !floatingInputValue.trim()) return;
		const question = floatingInputValue.trim();

		let prompt = selectedAction?.prompt ?? '';
		let toolIds = [];

		// Handle: {{variableId|tool:id="toolId"}} pattern
		// This regex captures variableId and toolId from {{variableId|tool:id="toolId"}}
		const varToolPattern = /\{\{(.*?)\|tool:id="([^"]+)"\}\}/g;
		prompt = prompt.replace(varToolPattern, (match, variableId, toolId) => {
			toolIds.push(toolId);
			return variableId; // Replace with just variableId
		});

		// legacy {{TOOL:toolId}} pattern (for backward compatibility)
		let toolIdPattern = /\{\{TOOL:([^\}]+)\}\}/g;
		let match;
		while ((match = toolIdPattern.exec(prompt)) !== null) {
			toolIds.push(match[1]);
		}

		// Remove all TOOL placeholders from the prompt
		prompt = prompt.replace(toolIdPattern, '');

		if (prompt.includes('{{INPUT_CONTENT}}') && floatingInput) {
			prompt = prompt.replace('{{INPUT_CONTENT}}', floatingInputValue);
			floatingInputValue = '';
		}

		prompt = prompt.replace('{{CONTENT}}', selectedText);
		prompt = prompt.replace('{{SELECTED_CONTENT}}', selectedContent);

		content = prompt;
		chatContent = actionId === 'ask' && selectedAction.prompt === '{{SELECTED_CONTENT}}\n\n\n{{INPUT_CONTENT}}'
			? `⤷ ${selectedText.trim()}\n${question}`
			: content;
		responseContent = '';
		responseReasoning = '';
		responseDone = false;
		responseError = '';
		const requestModel = model;
		responseModel = requestModel;
		const version = ++requestVersion;
		const requestController = new AbortController();
		controller = requestController;
		try {
			const prepared = prepareModel ? await prepareModel(requestModel) : {params: {}};
			if (!prepared) {
				if (version === requestVersion) responseError = $i18n.t('Could not load the selected model.');
				return;
			}
			if (version !== requestVersion || requestController.signal.aborted) return;
			const [res] = await chatCompletion(localStorage.token, {
			...prepared,
			model: requestModel,
			params: getSelectionActionParams(prepared.params, $models.find((m) => m.id === requestModel) ?? {id: requestModel}),
			model_item: $models.find((m) => m.id === requestModel),
			session_id: $socket?.id,
			chat_id: $chatId,
			messages: [
				...messages,
				{
					role: 'user',
					content: content
				}
			].map((message) => ({
				role: message.role,
				content: message.content
			})),
			...(toolIds.length > 0
				? {
						tool_ids: toolIds
						// params: {
						// 	function_calling: 'native'
						// }
					}
				: {}),

			stream: true
		}, undefined, requestController);
			if (!res?.ok || !res.body) throw new Error($i18n.t('An error occurred while fetching the answer'));
			const stream = createSelectionActionStream(res.body);
			for await (const update of stream) {
				if (version !== requestVersion || requestController.signal.aborted) break;
				const follow = !responseContainer || responseContainer.scrollHeight - responseContainer.clientHeight <= responseContainer.scrollTop + 50;
				responseContent += update.value;
				responseReasoning += update.reasoning;
				await tick();
				if (follow) await autoScroll();
				if (update.done) break;
			}
			if (version === requestVersion && !requestController.signal.aborted) {
				if (!responseMarkdown.trim()) throw new Error($i18n.t('An error occurred while fetching the answer'));
				const follow = !responseContainer || responseContainer.scrollHeight - responseContainer.clientHeight <= responseContainer.scrollTop + 50;
				responseDone = true;
				await tick();
				if (follow) await autoScroll();
			}
		} catch (error) {
			if (version === requestVersion && !requestController.signal.aborted) {
				responseError = error?.message ?? $i18n.t('An error occurred while fetching the answer');
				toast.error(responseError);
			}
		} finally {
			if (version === requestVersion) controller = null;
		}
	};

	const addHandler = async () => {
		const messages = [
			{
				role: 'user',
				content: chatContent
			},
			{
				role: 'assistant',
				content: removeReasoningControlTokens(responseMarkdown)
			}
		];

		onAdd({
			modelId: responseModel,
			parentId: messageId,
			messages: messages
		});
	};

	export const closeHandler = () => {
		requestVersion += 1;
		if (controller) {
			controller.abort();
		}

		selectedAction = null;
		selectedText = '';
		responseContent = null;
		responseReasoning = '';
		responseDone = false;
		responseError = '';
		controller = null;
		floatingInput = false;
		floatingInputValue = '';
	};

	onDestroy(() => {
		requestVersion += 1;
		if (controller) {
			controller.abort();
		}
	});
</script>

<div
	id={`floating-buttons-${id}`}
	class="fixed text-xs z-9999 max-w-[calc(100vw-16px)]"
	style="display: none"
	use:portal
	on:wheel|stopPropagation
	on:touchmove|stopPropagation
>
	{#if responseContent === null}
		{#if !floatingInput}
			<div
				class="flex flex-row shrink-0 overflow-hidden bg-white dark:bg-gray-850 dark:text-gray-100 text-medium rounded-lg shadow-xl border border-gray-100 dark:border-gray-800"
			>
				{#each toolbarActions as action}
					<button
						aria-label={getSelectionActionLabel(action, (key) => $i18n.t(key))}
						class="px-2 py-[3px] hover:bg-gray-50 dark:hover:bg-gray-800 flex items-center min-w-fit transition"
						on:click={async () => {
							selectedText = window.getSelection().toString();
							selectedAction = action;

							if (action.prompt.includes('{{INPUT_CONTENT}}')) {
								floatingInput = true;
								floatingInputValue = '';

								await tick();
								setTimeout(() => {
									const input = document.getElementById('floating-message-input');
									if (input) {
										input.focus();
									}
								}, 0);
							} else {
								actionHandler(action.id);
							}
						}}
					>
						<div class="shrink-0">{getSelectionActionLabel(action, (key) => $i18n.t(key))}</div>
					</button>
				{/each}
			</div>
		{:else}
			<div
				class="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 pl-3 pr-[calc(0.375rem-1px)] py-[calc(0.375rem-1px)] dark:text-gray-100 bg-white dark:bg-gray-850 border border-gray-100 dark:border-gray-800 w-72 max-w-full rounded-xl shadow-xl"
			>
				<input
					type="text"
					id="floating-message-input"
					autocomplete="off"
					class="h-7 min-w-0 w-full m-0 p-0 leading-5 placeholder:opacity-75 bg-transparent outline-hidden text-sm"
					placeholder={$i18n.t('Ask a question')}
					aria-label={$i18n.t('Ask a question')}
					bind:value={floatingInputValue}
					on:keydown={(e) => {
						if (e.key === 'Enter' && !e.isComposing) {
							actionHandler(selectedAction?.id);
						}
					}}
				/>

					<button
						aria-label={$i18n.t('Submit question')}
						disabled={!floatingInputValue.trim()}
						class="{floatingInputValue !== ''
							? 'bg-black text-white hover:bg-gray-900 dark:bg-white dark:text-black dark:hover:bg-gray-100 '
							: 'text-white bg-gray-200 dark:text-gray-900 dark:bg-gray-700 disabled'} grid size-7 place-items-center transition rounded-full p-0"
						on:click={() => {
							actionHandler(selectedAction?.id);
						}}
					>
						<svg
							xmlns="http://www.w3.org/2000/svg"
							viewBox="0 0 16 16"
							fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"
							aria-hidden="true" class="block size-4"
						>
							<path
								d="M8 13.25V2.75m-4.5 4.5L8 2.75l4.5 4.5"
							/>
						</svg>
					</button>
			</div>
		{/if}
	{:else}
		<div
			class="bg-white dark:bg-gray-850 dark:text-gray-100 rounded-2xl overflow-hidden px-2 pt-1.5 pb-2 shadow-xl w-80 max-w-full border border-gray-100 dark:border-gray-800"
		>
			<div class="grid min-h-8 grid-cols-[minmax(0,1fr)_2rem] items-start">
				<div class="text-medium max-h-28 min-w-0 overflow-y-auto overscroll-contain px-2.5 pt-2 font-medium">
					<Markdown id={`${id}-float-prompt`} {content} />
				</div>
				{#if responseDone && !responseError && responseMarkdown.trim()}
					<Tooltip content={$i18n.t('Add')} touch={false}>
						<button type="button" aria-label={$i18n.t('Add')} class="grid size-8 place-items-center rounded-lg text-gray-500 hover:bg-gray-100 dark:text-gray-400 dark:hover:bg-gray-800" on:click={addHandler}>
							<AddFile />
						</button>
					</Tooltip>
				{/if}
			</div>

			<div class="text-medium w-full min-h-0">
				<div
					class="max-h-[min(20rem,45dvh)] overflow-y-auto overscroll-contain w-full markdown-prose-xs px-2.5 pt-3 pb-0.5 rounded-xl"
					style="scrollbar-gutter: stable;"
					data-selection-response
					bind:this={responseContainer}
				>
					{#if responseError}
						<div role="alert">{responseError}</div>
					{:else if !responseMarkdown.trim()}
						<Skeleton size="sm" />
					{:else}
						<Markdown id={`${id}-float-response`} content={removeReasoningControlTokens(responseMarkdown)} done={responseDone} model={$models.find((m) => m.id === responseModel)} />
					{/if}

				</div>
			</div>
		</div>
	{/if}
</div>

<style>
	#floating-message-input { padding-bottom: 0.25rem; }
	[data-selection-response] > :global(:last-child) { margin-bottom: 0; }
</style>
