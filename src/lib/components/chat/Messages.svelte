<script context="module" lang="ts">
	const DEFAULT_MESSAGES_COUNT = 30;
	const MESSAGE_LOAD_INCREMENT = 40;
</script>

<script lang="ts">
	import { v4 as uuidv4 } from 'uuid';
	import { chats, user as _user, currentChatPage, temporaryChatEnabled } from '$lib/stores';
	import { tick, getContext, setContext, onDestroy, createEventDispatcher } from 'svelte';
	const dispatch = createEventDispatcher();

	import { toast } from 'svelte-sonner';
	import { validSelection } from '$lib/utils/chatIntegration';
	import { models } from '$lib/stores';
	import { getChatList, updateChatById } from '$lib/apis/chats';
	import { lockHistoryScroll, observeHistoryBoundary, waitForHistoryLayout } from '$lib/utils/historyScrollLock';

	import Message from './Messages/Message.svelte';
	import VirtualMessage from './Messages/VirtualMessage.svelte';
	import OrbitingSpheres from '../common/OrbitingSpheres.svelte';

	import ChatPlaceholder from './ChatPlaceholder.svelte';

	const i18n = getContext('i18n');

	export let className = 'h-full flex pt-8';

	export let chatId = '';
	export let user = $_user;

	export let prompt: any = '';
	export let history: any = {};
	export let selectedModels: any[] = [];
	export let atSelectedModel: any = null;

	let messages: any[] = [];

	export let setInputText: Function = () => {};

	export let sendMessage: Function;
	export let continueResponse: Function;
	export let regenerateResponse: Function;
	export let mergeResponses: Function = () => {};

	export let chatActionHandler: Function = () => {};
	export let showMessage: Function = () => {};
	export let submitMessage: Function = () => {};
	export let addMessages: Function = () => {};

	export let readOnly = false;
	export let editCodeBlock = false;

	export let topPadding = false;
	export let bottomPadding = false;
	export let autoScroll;
	export let bottomSpacerHeight = 0;

	export let onSelect = (e) => {};

	export let messagesCount: number | null = DEFAULT_MESSAGES_COUNT;
	let messagesLoading = false;
	let messagesCountChatId = '';
	let historyLoader: HTMLDivElement;
	let historyLoaderTop = 0;
	let historyLoadController: AbortController | null = null;

	const getMessagesContainer = () =>
		document.getElementById('messages-container') as HTMLElement | null;

	const getMessageElementId = (element: HTMLElement) => element.id.replace(/^message-/, '');

	const getTopVisibleMessageAnchor = () => {
		const element = getMessagesContainer();
		if (!element) return null;

		const containerRect = element.getBoundingClientRect();
		const windows = Array.from(element.querySelectorAll<HTMLElement>('[data-message-window]'))
			.filter((row) => row.getBoundingClientRect().height > 0);
		const messageElements = windows.length ? windows : Array.from(
			element.querySelectorAll<HTMLElement>('[id^="message-"]')
		).filter((messageElement) => history.messages?.[getMessageElementId(messageElement)]);

		for (const messageElement of messageElements) {
			const rect = messageElement.getBoundingClientRect();
			if (rect.bottom >= containerRect.top + 1) {
				return {
					element: messageElement,
					messageId: getMessageElementId(messageElement),
					offsetTop: rect.top - containerRect.top,
					scrollTop: element.scrollTop,
					scrollHeight: element.scrollHeight
				};
			}
		}

		return null;
	};

	const restoreTopVisibleMessageAnchor = (anchor: any) => {
		const element = getMessagesContainer();
		if (!element || !anchor) return;

		const messageElement = anchor.element?.isConnected ? anchor.element : null;
		if (!messageElement) {
			element.scrollTop = anchor.scrollTop + element.scrollHeight - anchor.scrollHeight;
			return;
		}

		const containerRect = element.getBoundingClientRect();
		const messageRect = messageElement.getBoundingClientRect();
		const nextScrollTop = element.scrollTop + messageRect.top - containerRect.top - anchor.offsetTop;

		if (Math.abs(element.scrollTop - nextScrollTop) > 0.5) {
			element.scrollTop = nextScrollTop;
		}
	};

	$: if (chatId && chatId !== messagesCountChatId) {
		historyLoadController?.abort();
		messagesCountChatId = chatId;
		messagesCount = DEFAULT_MESSAGES_COUNT;
		messagesLoading = false;
	}

	const loadMoreMessages = async () => {
		if (messagesLoading || historyLoadController || messagesCount === null) return;

		messagesLoading = true;
		const anchor = getTopVisibleMessageAnchor();
		const viewport = getMessagesContainer();
		historyLoaderTop = Math.max(0,
			(historyLoader?.getBoundingClientRect().top ?? 0) - (viewport?.getBoundingClientRect().top ?? 0)
		);
		const controller = new AbortController();
		historyLoadController = controller;
		const lock = viewport ? lockHistoryScroll(viewport, () => restoreTopVisibleMessageAnchor(anchor)) : null;
		controller.signal.addEventListener('abort', () => lock?.release(false), { once: true });
		try {
			messagesCount += MESSAGE_LOAD_INCREMENT;
			buildMessages();
			await tick();
			if (viewport && !controller.signal.aborted) {
				lock?.synchronize();
				await waitForHistoryLayout(viewport, () => lock?.synchronize(), () =>
					!viewport.querySelector('[data-message-measured="false"]'), controller.signal
				);
			}
		} finally {
			if (historyLoadController === controller) {
				messagesLoading = false;
				await tick();
				lock?.release();
				historyLoadController = null;
			} else lock?.release(false);
		}
	};

	let pendingRebuild: number | null = null;
	let lastCurrentId: string | null = null;

	const buildMessages = () => {
		let _messages: any[] = [];

		let message = history.messages[history.currentId];
		const visitedMessageIds = new Set();

		while (message && (messagesCount !== null ? _messages.length <= messagesCount : true)) {
			if (visitedMessageIds.has(message.id)) {
				console.warn('Circular dependency detected in message history', message.id);
				break;
			}
			visitedMessageIds.add(message.id);

			_messages.push(message);
			message = message.parentId !== null ? history.messages[message.parentId] : null;
		}

		messages = _messages.reverse();
	};

	// Throttle message list rebuilds to once per animation frame during streaming.
	// Structural changes (currentId change) always rebuild immediately.
	const handleHistoryChange = (currentId: string | null, _messages: any) => {
		if (!currentId) {
			messages = [];
			return;
		}

		const currentIdChanged = currentId !== lastCurrentId;
		lastCurrentId = currentId;

		if (currentIdChanged) {
			// Structural change: new chat, navigation, new message — rebuild immediately
			cancelAnimationFrame(pendingRebuild);
			pendingRebuild = null;
			buildMessages();
		} else if (_messages) {
			// Content update (streaming) — throttle to once per frame
			if (!pendingRebuild) {
				pendingRebuild = requestAnimationFrame(() => {
					pendingRebuild = null;
					buildMessages();
				});
			}
		}
	};

	$: handleHistoryChange(history.currentId, history.messages);

	$: if (autoScroll && bottomPadding) {
		(async () => {
			await tick();
			scrollToBottom();
		})();
	}

	const scrollToBottom = () => {
		const element = document.getElementById('messages-container');
		element.scrollTop = element.scrollHeight;
	};

	const updateChat = async () => {
		if (!$temporaryChatEnabled) {
			history = history;
			await tick();
			await updateChatById(localStorage.token, chatId, {
				history: history,
				messages: messages
			});

			currentChatPage.set(1);
			await chats.set(await getChatList(localStorage.token, $currentChatPage));
		}
	};

	let branchNavigating = false;
	let branchRestoreFrame = 0;
	let branchAnchor: { id: string; parentId: string | null; role: string; offset: number } | null = null;
	let branchWindowIds = new Set<string>();
	const beginBranchNavigation = (messageId: string) => {
		cancelAnimationFrame(branchRestoreFrame);
		branchNavigating = true;
		autoScroll = false;
		branchWindowIds = new Set(messages.map((message) => message.id));
		const viewport = getMessagesContainer();
		const element = document.getElementById(`message-${messageId}`);
		const source = history.messages[messageId];
		branchAnchor = viewport && element && source ? {
			id: messageId, parentId: source.parentId, role: source.role,
			offset: element.getBoundingClientRect().top - viewport.getBoundingClientRect().top
		} : null;
		return viewport?.scrollTop ?? 0;
	};
	const restoreBranchScroll = async (scrollTop: number) => {
		const anchor = branchAnchor;
		let anchorId: string | null = null;
		let message = history.messages[history.currentId];
		let distance = 0;
		let requiredCount = 0;
		const visited = new Set<string>();
		while (message && !visited.has(message.id)) {
			visited.add(message.id);
			if (branchWindowIds.has(message.id)) requiredCount = distance;
			if (!anchorId && anchor && (message.id === anchor.id ||
				(message.parentId === anchor.parentId && message.role === anchor.role))) {
				anchorId = message.id;
				requiredCount = Math.max(requiredCount, distance);
			}
			distance++;
			message = history.messages[message.parentId];
		}
		// Keep the shared, already loaded prefix when the new branch has a longer tail.
		if (anchorId && messagesCount !== null && requiredCount !== messagesCount) {
			messagesCount = requiredCount;
			buildMessages();
		}
		await tick();
		// Multi-model groups initialize their selected response in a nested mount update.
		await tick();
		const align = () => {
			const viewport = getMessagesContainer();
			if (!viewport) return;
			const element = anchorId ? document.getElementById(`message-${anchorId}`) : null;
			viewport.scrollTop = anchor && element
				? viewport.scrollTop + element.getBoundingClientRect().top - viewport.getBoundingClientRect().top - anchor.offset
				: Math.min(scrollTop, Math.max(0, viewport.scrollHeight - viewport.clientHeight));
		};
		align();
		branchRestoreFrame = requestAnimationFrame(() => { align(); branchNavigating = false; branchAnchor = null; branchWindowIds.clear(); });
	};
	setContext('branch-navigation', { begin: beginBranchNavigation, restore: restoreBranchScroll, active: () => branchNavigating });

	const gotoMessage = async (message: any, idx: number) => {
		const scrollTop = beginBranchNavigation(message.id);
		// Determine the correct sibling list (either parent's children or root messages)
		let siblings;
		if (message.parentId !== null) {
			siblings = history.messages[message.parentId].childrenIds;
		} else {
			siblings = (Object.values(history.messages) as any[])
				.filter((msg) => msg.parentId === null)
				.map((msg) => msg.id);
		}

		// Clamp index to a valid range
		idx = Math.max(0, Math.min(idx, siblings.length - 1));

		let messageId = siblings[idx];

		// If we're navigating to a different message
		if (message.id !== messageId) {
			// Drill down to the deepest child of that branch
			let messageChildrenIds = history.messages[messageId].childrenIds;
			while (messageChildrenIds.length !== 0) {
				messageId = messageChildrenIds.at(-1);
				messageChildrenIds = history.messages[messageId].childrenIds;
			}

			history.currentId = messageId;
		}

		await restoreBranchScroll(scrollTop);
	};

	const showPreviousMessage = async (message) => {
		const scrollTop = beginBranchNavigation(message.id);
		if (message.parentId !== null) {
			let messageId =
				history.messages[message.parentId].childrenIds[
					Math.max(history.messages[message.parentId].childrenIds.indexOf(message.id) - 1, 0)
				];

			if (message.id !== messageId) {
				let messageChildrenIds = history.messages[messageId].childrenIds;

				while (messageChildrenIds.length !== 0) {
					messageId = messageChildrenIds.at(-1);
					messageChildrenIds = history.messages[messageId].childrenIds;
				}

				history.currentId = messageId;
			}
		} else {
			let childrenIds = (Object.values(history.messages) as any[])
				.filter((message) => message.parentId === null)
				.map((message) => message.id);
			let messageId = childrenIds[Math.max(childrenIds.indexOf(message.id) - 1, 0)];

			if (message.id !== messageId) {
				let messageChildrenIds = history.messages[messageId].childrenIds;

				while (messageChildrenIds.length !== 0) {
					messageId = messageChildrenIds.at(-1);
					messageChildrenIds = history.messages[messageId].childrenIds;
				}

				history.currentId = messageId;
			}
		}

		await restoreBranchScroll(scrollTop);
	};

	const showNextMessage = async (message) => {
		const scrollTop = beginBranchNavigation(message.id);
		if (message.parentId !== null) {
			let messageId =
				history.messages[message.parentId].childrenIds[
					Math.min(
						history.messages[message.parentId].childrenIds.indexOf(message.id) + 1,
						history.messages[message.parentId].childrenIds.length - 1
					)
				];

			if (message.id !== messageId) {
				let messageChildrenIds = history.messages[messageId].childrenIds;

				while (messageChildrenIds.length !== 0) {
					messageId = messageChildrenIds.at(-1);
					messageChildrenIds = history.messages[messageId].childrenIds;
				}

				history.currentId = messageId;
			}
		} else {
			let childrenIds = (Object.values(history.messages) as any[])
				.filter((message) => message.parentId === null)
				.map((message) => message.id);
			let messageId =
				childrenIds[Math.min(childrenIds.indexOf(message.id) + 1, childrenIds.length - 1)];

			if (message.id !== messageId) {
				let messageChildrenIds = history.messages[messageId].childrenIds;

				while (messageChildrenIds.length !== 0) {
					messageId = messageChildrenIds.at(-1);
					messageChildrenIds = history.messages[messageId].childrenIds;
				}

				history.currentId = messageId;
			}
		}

		await restoreBranchScroll(scrollTop);
	};

	const rateMessage = async (messageId, rating) => {
		history.messages[messageId].annotation = {
			...history.messages[messageId].annotation,
			rating: rating
		};

		await updateChat();
	};

	import { getVideoGenerationFeatures } from '$lib/utils/videoGeneration';
	import { standaloneMedia } from '$lib/utils/standaloneMedia';
	const editMessage = async (messageId, { content, files, meshFeatures = null }, submit = true) => {
		const mediaFeatures=meshFeatures ?? history.messages[messageId]?.standalone_media_features;
		const editingLesson = history.messages[messageId]?.guided_learning === true;
		const original = history.messages[messageId];
		const selection = original?.composerIntegration;
		if (!atSelectedModel && (selectedModels ?? []).filter((id) => id).length === 0 && !standaloneMedia(mediaFeatures)) {
			toast.error($i18n.t('Model not selected'));
			return false;
		}
		if (history.messages[messageId].role === 'user') {
			if (submit) {
				// New user message
				let userPrompt = content;
				let userMessageId = uuidv4();
				const videoFeatures = getVideoGenerationFeatures(history.messages[messageId],
					(history.messages[messageId].childrenIds ?? []).map((id) => history.messages[id]));

				let userMessage = {
					id: userMessageId,
					parentId: history.messages[messageId].parentId,
					childrenIds: [],
					role: 'user',
					content: userPrompt,
					...(validSelection(selection) ? { composerIntegration: structuredClone(selection) } : {}),
					...(editingLesson ? { guided_learning: true } : {}),
					...(videoFeatures ? { video_generation_features: videoFeatures } : {}),
					...(mediaFeatures ? {standalone_media_features:mediaFeatures} : {}),
					...(files && { files: files }),
					models: selectedModels,
					timestamp: Math.floor(Date.now() / 1000) // Unix epoch
				};

				let messageParentId = history.messages[messageId].parentId;

				if (messageParentId !== null) {
					history.messages[messageParentId].childrenIds = [
						...history.messages[messageParentId].childrenIds,
						userMessageId
					];
				}

				history.messages[userMessageId] = userMessage;
				history.currentId = userMessageId;

				await tick();
				await sendMessage(history, userMessageId);
			} else {
				// Edit user message
				history.messages[messageId].content = content;
				history.messages[messageId].files = files;
				await updateChat();
			}
		} else {
			if (submit) {
				// New response message
				const responseMessageId = uuidv4();
				const message = history.messages[messageId];
				const parentId = message.parentId;

				const responseMessage = {
					...message,
					id: responseMessageId,
					parentId: parentId,
					childrenIds: [],
					files: undefined,
					content: content,
					timestamp: Math.floor(Date.now() / 1000) // Unix epoch
				};

				history.messages[responseMessageId] = responseMessage;
				history.currentId = responseMessageId;

				// Append messageId to childrenIds of parent message
				if (parentId !== null) {
					history.messages[parentId].childrenIds = [
						...history.messages[parentId].childrenIds,
						responseMessageId
					];
				}

				await updateChat();
			} else {
				// Edit response message
				history.messages[messageId].originalContent = history.messages[messageId].content;
				history.messages[messageId].content = content;
				await updateChat();
			}
		}
	};

	const actionMessage = async (actionId, message, event = null) => {
		await chatActionHandler(chatId, actionId, message.model, message.id, event);
	};

	const saveMessage = async (messageId, message) => {
		if (!history.messages?.[messageId]) {
			return;
		}

		history.messages[messageId] = message;
		await updateChat();
	};

	const deleteMessage = async (messageId) => {
		const messageToDelete = history.messages[messageId];
		const parentMessageId = messageToDelete.parentId;
		const childMessageIds = messageToDelete.childrenIds ?? [];

		// Collect all grandchildren
		const grandchildrenIds = childMessageIds.flatMap(
			(childId) => history.messages[childId]?.childrenIds ?? []
		);

		// Update parent's children
		if (parentMessageId && history.messages[parentMessageId]) {
			history.messages[parentMessageId].childrenIds = [
				...history.messages[parentMessageId].childrenIds.filter((id) => id !== messageId),
				...grandchildrenIds
			];
		}

		// Update grandchildren's parent
		grandchildrenIds.forEach((grandchildId) => {
			if (history.messages[grandchildId]) {
				history.messages[grandchildId].parentId = parentMessageId;
			}
		});

		// Delete the message and its children
		[messageId, ...childMessageIds].forEach((id) => {
			delete history.messages[id];
		});

		showMessage({ id: parentMessageId }, false);
	};

	onDestroy(() => {
		cancelAnimationFrame(branchRestoreFrame);
		historyLoadController?.abort();
		cancelAnimationFrame(pendingRebuild);
	});

	const triggerScroll = () => {
		if (autoScroll) {
			const element = document.getElementById('messages-container');
			autoScroll = element.scrollHeight - element.scrollTop <= element.clientHeight + 50;
			setTimeout(() => {
				scrollToBottom();
			}, 100);
		}
	};
</script>

<div class={className} data-messages-content>
	{#if Object.keys(history?.messages ?? {}).length == 0}
		<ChatPlaceholder modelIds={selectedModels} {atSelectedModel} {onSelect} />
	{:else}
		<div class="w-full pt-2">
			{#key chatId}
				<section class="w-full" aria-labelledby="chat-conversation">
					<h2 class="sr-only" id="chat-conversation">{$i18n.t('Chat Conversation')}</h2>
					{#if messagesLoading || messages.at(0)?.parentId !== null}
						<div
							bind:this={historyLoader}
							class="w-full h-6 flex items-center justify-center pointer-events-none"
							class:sticky={messagesLoading}
							class:z-20={messagesLoading}
							style:top={messagesLoading ? `${historyLoaderTop}px` : undefined}
							role="status"
							aria-label={$i18n.t('Loading...')}
							data-history-loader
							use:observeHistoryBoundary={loadMoreMessages}
						>
							<OrbitingSpheres className=" size-4" />
						</div>
					{/if}
					<ul role="log" aria-live="polite" aria-relevant="additions" aria-atomic="false">
						{#each messages as message, messageIdx (message.id)}
							<VirtualMessage
								messageId={message.id}
								enabled={messages.length > DEFAULT_MESSAGES_COUNT}
								keepMounted={messageIdx >= messages.length - 6 || message.done === false}
							>
							<Message
								{chatId}
								bind:history
								{selectedModels}
								messageId={message.id}
								idx={messageIdx}
								{user}
								{setInputText}
								{gotoMessage}
								{showPreviousMessage}
								{showNextMessage}
								{updateChat}
								{editMessage}
								{deleteMessage}
								{rateMessage}
								{actionMessage}
								{saveMessage}
								{submitMessage}
								{regenerateResponse}
								{continueResponse}
								{mergeResponses}
								{addMessages}
								{triggerScroll}
								{readOnly}
								{editCodeBlock}
								{topPadding}
							/>
							</VirtualMessage>
						{/each}
					</ul>
					{#if bottomSpacerHeight > 0}
						<div
							aria-hidden="true"
							data-generation-spacer
							class="shrink-0 pointer-events-none"
							style="height: {bottomSpacerHeight}px;"
						/>
					{/if}
				</section>
				<div class="pb-4" />
				{#if bottomPadding}
					<div class="  pb-6" />
				{/if}
			{/key}
		</div>
	{/if}
</div>
