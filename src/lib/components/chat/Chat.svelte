<script lang="ts">
	import { recordIntegrationUse } from '$lib/utils/integrationSuggestions';
	import { v4 as uuidv4 } from 'uuid';
	import { toast } from 'svelte-sonner';
	import { PaneGroup, Pane, type PaneAPI } from 'paneforge';

	import { flushSync, getContext, setContext, onMount, tick } from 'svelte';
	import { fade } from 'svelte/transition';
	const i18n: Writable<i18nType> = getContext('i18n');

	import { afterNavigate, goto } from '$app/navigation';
	import { page } from '$app/stores';

	import { get, type Unsubscriber, type Writable } from 'svelte/store';
	import type { i18n as i18nType } from 'i18next';
	import { NEVEAI_BASE_URL } from '$lib/constants';

	import { chatId, chats, config, type Model, models, tags as allTags, settings, banners, user, socket, audioQueue, showControls, showCallOverlay, currentChatPage, temporaryChatEnabled, mobile, chatTitle, showArtifacts, artifactContents, tools, toolServers, terminalServers, selectedFolder, pinnedChats, showEmbeds, selectedTerminalId, showFileNavPath, showFileNavDir, activeChatIds } from '$lib/stores';
	import {getConversationArtifacts} from '$lib/utils/artifactResults';
	import { artifactSelection, artifactPanelActive, artifactGenerating } from '$lib/stores';

	import { NEVEAI_API_BASE_URL } from '$lib/constants';

	import {
		convertMessagesToHistory,
		copyToClipboard,
		getMessageContentParts,
		createMessagesList,
		getPromptVariables,
		processDetails,
		removeAllDetails,
		isYoutubeUrl,
		displayFileHandler
	} from '$lib/utils';
	import { AudioQueue } from '$lib/utils/audio';
	import { getUsageContextWindow } from '$lib/utils/chatUsage';
	import { activateDeferredChatImages } from '$lib/utils/deferredChatImage';
	import { prepareLoadedChatLayout } from '$lib/utils/loadedChatLayout';
	import { RESIDUAL_CHAT_SCROLL_ATTRIBUTE, stabilizeResidualChatScroll } from '$lib/utils/residualChatScroll';

	import {
		createNewChat,
		getAllTags,
		getChatById,
		getChatList,
		getPinnedChatList,
		getTagsById,
		updateChatById,
		updateChatFolderIdById
	} from '$lib/apis/chats';
	import { generateOpenAIChatCompletion } from '$lib/apis/openai';
	import { processWeb, processYoutubeVideo } from '$lib/apis/retrieval';
	import { getAndUpdateUserLocation, updateUserSettings } from '$lib/apis/users';
	import { chatCompleted, chatAction, generateMoACompletion, stopTask, getTaskIdsByChatId, getModels } from '$lib/apis';
	import { getTools } from '$lib/apis/tools';
	import { getModelById } from '$lib/apis/models';
	import { createOpenAITextStream } from '$lib/apis/streaming';
	import {
		getLoadedLocalModels,
		getMmProjFiles,
		getLlamaCppStatus,
		loadLocalModel,
		normalizeLlamaCppErrorMessage,
		unloadLocalModel,
		type LocalModel
	} from '$lib/apis/llamacpp';
	import { findMatchingMmproj } from '$lib/utils/mmproj';
	import { getMessageAnchorScrollTop, getMessageScrollAnchor } from '$lib/utils/messageScrollAnchor';
	import { prepareUserMessageImageLayout } from '$lib/utils/userMessageImageLayout';
	import {
		consumeGenerationSpacerHeight,
		getActiveGenerationScrollLimit,
		getMessagesContentHeight,
		hasHiddenMessageContentBelow,
		hasScrollableChatContent
	} from '$lib/utils/messageScrollGeometry';
	import { SYNC_COMPOSER_LAYOUT } from '$lib/utils/animateComposerHeight';
	import { getAccordionScrollPosition } from '$lib/utils/accordionScrollPosition';
	import { dismissTooltipsOnMediaScroll } from '$lib/utils/mediaGenerationHover';
	import { HISTORY_LAYOUT_EVENT } from '$lib/utils/historyScrollLock';
	import { getLocalModelLoadPreferences, getContextCompactionPreference } from '$lib/utils/llamacppLoadPreferences';
	import { legacyLearningId, normalizeLearningRequestFeatures } from '$lib/utils/guidedLearning';
	import { updateFolderById } from '$lib/apis/folders';

	import Banner from '../common/Banner.svelte';
	import MessageInput from '$lib/components/chat/MessageInput.svelte';
	import Messages from '$lib/components/chat/Messages.svelte';
	import Navbar from '$lib/components/chat/Navbar.svelte';
	import ChatControls from './ChatControls.svelte';
	import ModelSettingsSheet from './ModelSettingsSheet.svelte';
	import EventConfirmDialog from '../common/ConfirmDialog.svelte';
	import Placeholder from './Placeholder.svelte';
	import FilesOverlay from './MessageInput/FilesOverlay.svelte';
	import NotificationToast from '../NotificationToast.svelte';
	import OrbitingSpheres from '../common/OrbitingSpheres.svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import Sidebar from '../icons/Sidebar.svelte';
	import Image from '../common/Image.svelte';
	import { getBanners } from '$lib/apis/configs';

	export let chatIdProp = '';

	let loading = true;
	let loadedChatViewportReady = !chatIdProp;
	let deferLoadedChatMessages = false;

	const eventTarget = new EventTarget();
	let controlPane: PaneAPI | undefined;
	let controlPaneComponent: ChatControls | undefined;

	let messageInput: MessageInput | undefined;

	let autoScroll = true;
	let reopenedTurnId: string | null = null;
	let anchoredGeneratingMessageId: string | null = null;
	let visualMediaGenerationAnchorId: string | null = null;
	let showScrollToBottomButton = false;
	let scrollToBottomButtonSuppressUntil = 0;
	let scrollToBottomButtonSuppressTimer: ReturnType<typeof setTimeout> | null = null;
	let generationBottomSpacerHeight = 0;
	let bottomNavigationFrame: number | null = null;
	let cancelBottomNavigation: (() => void) | null = null;
	let scrollStateRAF: ReturnType<typeof requestAnimationFrame> | null = null;
	let generationAnchorRAF: ReturnType<typeof requestAnimationFrame>[] = [];
	let generationSpacerRAF: ReturnType<typeof requestAnimationFrame> | null = null;
	let generationSpacerScrollLimit: number | null = null;
	let generationSpacerScrollAllowance: number | null = null;
	let activeGenerationSpacerHeightLimit: number | null = null;
	let lastMessagesScrollTop = 0;
	let lastGenerationContentHeight: number | null = null;
	let generationSpacerUpwardScrollIntentUntil = 0;
	let loadedChatLayoutController: AbortController | null = null;
	let textGenerationAnchorScrollTop: number | null = null;
	let textGenerationAnchorUserMoved = false;
	let messagesBottomWheelLockUntil = 0;
	let messagesBottomWheelLockRAF: ReturnType<typeof requestAnimationFrame> | null = null;
	let messagesContainerElement: HTMLDivElement;

	let navbarElement;

	let showEventConfirmation = false;
	let eventConfirmationTitle = '';
	let eventConfirmationMessage = '';
	let eventConfirmationInput = false;
	let eventConfirmationInputPlaceholder = '';
	let eventConfirmationInputValue = '';
	let eventConfirmationInputType = '';
	let eventCallback = null;

	let selectedModels = [''];
	let atSelectedModel: Model | undefined;
	let selectedModelIds = [];
	$: if (atSelectedModel !== undefined) {
		selectedModelIds = [atSelectedModel.id];
	} else {
		selectedModelIds = selectedModels;
	}

	let selectedToolIds: string[] = [];

	let webSearchEnabled = false;
	let deepSearchEnabled = false;
	let learningEnabled = false;
	let fileGenerationEnabled = false;
	let stableDiffusionEnabled = false;
	let stableDiffusionQuality:

		| 'qwen_image_2s'
		| 'qwen_image_2_1_official' = 'qwen_image_2s';
	let stableDiffusionStyle: 'none' = 'none';
	let stableDiffusionResolution: '1:1' | '16:9' | '9:16' | '4:3' | '3:4' = '1:1';
	import { imageModePrompt, imageModeSubmissionError, imageModeIsSwap, imageModeOwnsAttachmentSpacing, imageSwapSlots, type ImageModeDisplay } from '$lib/utils/imageModes';
	let stableDiffusionModeOptions: import('$lib/utils/imageModes').ImageModeOptions = { mode: 'normal' };
	let musicGenerationEnabled = false;
	let videoGenerationEnabled = false;
	let model3dEnabled = false;
	import { normalizeModel3dQuality, type Model3dQuality } from '$lib/utils/model3dQuality';
	let model3dQuality: Model3dQuality = 'standard';
	import { normalizeVideoGenerationModel, normalizeVideoResolution, normalizeVideoDuration, snapshotVideoRequestFeatures, getVideoGenerationFeatures, type VideoGenerationModel, type VideoResolution, type VideoDuration } from '$lib/utils/videoGeneration';
	let videoGenerationModel: VideoGenerationModel = 'vdn_h3';
	let videoGenerationResolution: VideoResolution = '352p';
	let videoGenerationDuration: VideoDuration = '5s';
	let videoGenerationAspectRatio: '16:9' | '9:16' = '16:9';
	let videoPreferencesReady = false;
	$: if (videoPreferencesReady) {
		localStorage.setItem('neveai.videoModel', videoGenerationModel);
		localStorage.setItem('neveai.videoResolution', videoGenerationResolution);
		localStorage.setItem('neveai.videoDuration', videoGenerationDuration);
		localStorage.setItem('neveai.videoAspectRatio', videoGenerationAspectRatio);
	}
	let previousMediaGenerationEnabled =
		stableDiffusionEnabled || musicGenerationEnabled || videoGenerationEnabled || model3dEnabled;
	let stableDiffusionStandbyModel: LocalModel | null = null;
	let restoringStableDiffusionStandbyModel = false;
	let thinkingEnabled = true;
	let thinkingUnlimitedEnabled = false;
	let thinkingExtendedEnabled = true;


	let showCommands = false;

	let generating = false;
	let modelLoading = false;
	let dragged = false;
	let generationController: AbortController | null = null;

	const USER_MESSAGE_ANCHOR_TOP_OFFSET_PX = 128;
	const getGenerationBottomReadingPadding = () => 24;

	// Content buffer system: accumulate streaming content in plain JS (outside Svelte 5 proxy)
	// to avoid triggering deep reactivity on every token.
	const _contentBuffers = new Map();
	let _flushRAF = null;
	const CODE_BLOCK_SCROLL_INTERVAL_MS = 64;
	let codeBlockScrollTimer = null;
	let lastCodeBlockScrollAt = 0;

	const hasOpenCodeFence = (value = '') => {
		const text = typeof value === 'string' ? value : '';
		const fences = text.match(/(^|\n)(`{3,}|~{3,})/g);
		return Boolean(fences && fences.length % 2 === 1);
	};

	const isStreamingOpenCodeBlock = (messageId = history?.currentId) => {
		const message = history?.messages?.[messageId];
		if (!message || message.role !== 'assistant' || message.done === true) {
			return false;
		}

		return hasOpenCodeFence(_contentBuffers.get(messageId) ?? message.content ?? '');
	};

	const scheduleStreamingAwareScrollToBottom = (messageId = history?.currentId) => {
		if (!isStreamingOpenCodeBlock(messageId)) {
			scheduleScrollToBottom();
			return;
		}

		const now = performance.now();
		const remaining = Math.max(0, CODE_BLOCK_SCROLL_INTERVAL_MS - (now - lastCodeBlockScrollAt));

		if (!codeBlockScrollTimer) {
			codeBlockScrollTimer = setTimeout(() => {
				codeBlockScrollTimer = null;
				lastCodeBlockScrollAt = performance.now();
				scheduleScrollToBottom();
			}, remaining);
		}
	};

	const flushContentBuffers = () => {
		let hasChanges = false;
		let changedMessageId = null;
		for (const [msgId, bufContent] of _contentBuffers) {
			if (history.messages[msgId] && history.messages[msgId].content !== bufContent) {
				history.messages[msgId].content = bufContent;
				history.messages[msgId] = history.messages[msgId];
				hasChanges = true;
				changedMessageId = msgId;
			}
		}
		if (hasChanges) {
			scheduleScrollStateUpdate({ updateAutoScroll: !anchoredGeneratingMessageId });
			scheduleGenerationSpacerFit();
			if (autoScroll && !anchoredGeneratingMessageId) {
				scheduleStreamingAwareScrollToBottom(changedMessageId);
			}
		}
		// Continue RAF loop while buffers exist
		if (_contentBuffers.size > 0) {
			_flushRAF = requestAnimationFrame(flushContentBuffers);
		} else {
			_flushRAF = null;
		}
	};

	const startContentFlush = () => {
		if (!_flushRAF) {
			_flushRAF = requestAnimationFrame(flushContentBuffers);
		}
	};

	const stopContentFlush = (msgId) => {
		_contentBuffers.delete(msgId);
		if (_contentBuffers.size === 0 && _flushRAF) {
			cancelAnimationFrame(_flushRAF);
			_flushRAF = null;
		}
	};

	const CONTEXT_SIZE_ERROR_MESSAGE = 'O tamanho do contexto foi excedido.';

	const stringifyError = (error: unknown) => {
		if (typeof error === 'string') return error;
		try {
			return JSON.stringify(error);
		} catch {
			return `${error ?? ''}`;
		}
	};

	const normalizeContextSizeErrorMessage = (message: unknown) => {
		const text = stringifyError(message);
		const lower = text.toLowerCase();
		if (
			text.includes(CONTEXT_SIZE_ERROR_MESSAGE) ||
			lower.includes('exceed_context_size_error') ||
			lower.includes('context size has been exceeded') ||
			lower.includes('exceeds the available context size') ||
			(lower.includes('n_prompt_tokens') && lower.includes('n_ctx'))
		) {
			return CONTEXT_SIZE_ERROR_MESSAGE;
		}
		return text;
	};

	const isContextSizeError = (error: unknown) =>
		normalizeContextSizeErrorMessage(error) === CONTEXT_SIZE_ERROR_MESSAGE;

	const discardFailedContextTurn = () => {
		const failedResponse = history?.currentId ? history.messages[history.currentId] : null;
		if (
			!failedResponse ||
			failedResponse.role !== 'assistant' ||
			failedResponse.content ||
			!failedResponse.error ||
			!isContextSizeError(failedResponse.error)
		) {
			return false;
		}

		const failedUserMessage = failedResponse.parentId
			? history.messages[failedResponse.parentId]
			: null;
		if (!failedUserMessage || failedUserMessage.role !== 'user') {
			return false;
		}

		failedUserMessage.childrenIds = (failedUserMessage.childrenIds ?? []).filter(
			(messageId) => messageId !== failedResponse.id
		);
		delete history.messages[failedResponse.id];

		if (failedUserMessage.childrenIds.length > 0) {
			history.currentId = failedUserMessage.childrenIds.at(-1);
		} else {
			const previousMessageId = failedUserMessage.parentId ?? null;
			if (previousMessageId && history.messages[previousMessageId]) {
				history.messages[previousMessageId].childrenIds = (
					history.messages[previousMessageId].childrenIds ?? []
				).filter((messageId) => messageId !== failedUserMessage.id);
			}
			delete history.messages[failedUserMessage.id];
			history.currentId = previousMessageId;
		}

		history = history;
		return true;
	};

	let chat = null;
	let tags = [];

	let history: any = {
		messages: {},
		currentId: null
	};

	let taskIds = null;
	const awaitingTaskId = new Map<string, { stopped: boolean }>();

	// Chat Input
	let prompt = '';
	let chatFiles = [];
	let files: any[] = [];
	let params: Record<string, any> = {};


	const hasActiveChatResponse = () => {
		const currentMessage = history?.currentId ? history.messages[history.currentId] : null;
		return Boolean(
			taskIds ||
				generating ||
				(currentMessage?.role === 'assistant' && currentMessage?.done !== true)
		);
	};

	const showLocalModelLoadError = (err: any) => {
		const error = normalizeLlamaCppErrorMessage(err, 'Falha ao carregar modelo');
		if (error.includes('Predição de tokens')) {
			toast.error(error);
			return;
		}

		toast.error($i18n.t('Failed to verify/load model: {{error}}', { error }));
	};

	const restoreStableDiffusionStandbyModel = async () => {
		if (restoringStableDiffusionStandbyModel || !stableDiffusionStandbyModel) return;
		if (
			stableDiffusionEnabled ||
			musicGenerationEnabled ||
			videoGenerationEnabled ||
			hasActiveChatResponse()
		)
			return;

		const standbyModel = stableDiffusionStandbyModel;
		restoringStableDiffusionStandbyModel = true;
		modelLoading = true;

		try {
			const loadedModels = await getLoadedLocalModels(localStorage.token);
			if (loadedModels.some((loadedModel) => loadedModel.id === standbyModel.id)) {
				stableDiffusionStandbyModel = null;
				return;
			}

			const currentlyLoaded = loadedModels[0] ?? null;
			toast.info($i18n.t('Loading model... Please wait.'));

			if (currentlyLoaded) {
				try {
					await unloadLocalModel(localStorage.token, currentlyLoaded.id, $models.find((model) => model.id === currentlyLoaded.id)?.name);
				} catch (unloadErr) {
					console.warn(
						'Could not explicitly unload previous model (may already be inactive):',
						unloadErr
					);
				}
			}

			const standbyLoadPreferences = getLocalModelLoadPreferences();
			const standbyCacheType =
				standbyLoadPreferences.cache === 'default' ? 'f16' : standbyLoadPreferences.cache;
			const standbyTokenPrediction = normalizeLocalTokenPrediction(
				standbyLoadPreferences.tokenPrediction
			);
			const standbyContextShift = normalizeLocalContextShift(standbyLoadPreferences.contextShift);
			const standbySpeculativePreference =
				standbyLoadPreferences.speculative;
			const standbySpeculativeDecoding =
				isLocalContextShiftEnabled(standbyContextShift) ||
				isLocalTokenPredictionEnabled(standbyTokenPrediction)
					? 'off'
					: normalizeLocalSpeculativeDecoding(standbySpeculativePreference);

			await loadLocalModel(
				localStorage.token,
				standbyModel.filename,
				standbyModel.n_gpu_layers ?? -1,
				standbyModel.context_auto ? 0 : standbyModel.n_ctx ?? 8192,
				standbyModel.mmproj_filename ?? null,
				standbyCacheType,
				standbySpeculativeDecoding,
				isLocalContextShiftEnabled(standbyContextShift) ? 'off' : standbyTokenPrediction,
				standbyContextShift,
				$models.find((model) => model.id === standbyModel.id)?.name ?? standbyModel.filename.replace(/\.gguf$/i, ''),
				standbyModel.prioritize_gpu ?? false
			);

			stableDiffusionStandbyModel = null;
			models.set(await getModels(localStorage.token, null, false, true));
			toast.success($i18n.t('Model loaded successfully!'));
		} catch (err: any) {
			console.error('Failed to restore Stable Diffusion standby model:', err);
			showLocalModelLoadError(err);
		} finally {
			restoringStableDiffusionStandbyModel = false;
			modelLoading = false;
		}
	};

	$: {
		const mediaGenerationEnabled =
			stableDiffusionEnabled || musicGenerationEnabled || videoGenerationEnabled || model3dEnabled;
		if (previousMediaGenerationEnabled && !mediaGenerationEnabled) {
			void restoreStableDiffusionStandbyModel();
		}
		previousMediaGenerationEnabled = mediaGenerationEnabled;
	}

	// Message queue for storing messages while generating
	let messageQueue: {
		id: string;
		prompt: string;
		files: any[];
		features?: Record<string, any> | null;
		imageModeDisplay?: ImageModeDisplay;
	}[] = [];

	$: if (chatIdProp) {
		navigateHandler();
	}

	const navigateHandler = async () => {
		loadedChatLayoutController?.abort();
		loading = true;
		loadedChatViewportReady = false;
		deferLoadedChatMessages = true;

		// Save current queue to sessionStorage before navigating away
		if (messageQueue.length > 0 && $chatId) {
			sessionStorage.setItem(`chat-queue-${$chatId}`, JSON.stringify(messageQueue));
		}

		prompt = '';
		messageInput?.setText('');

		files = [];
		messageQueue = [];
		selectedToolIds = [];
		webSearchEnabled = false;
		deepSearchEnabled = false;
		learningEnabled = false;
		fileGenerationEnabled = false;
		stableDiffusionEnabled = false;
		musicGenerationEnabled = false;
		videoGenerationEnabled = false;
		model3dEnabled = false;

		const storageChatInput = sessionStorage.getItem(
			`chat-input${chatIdProp ? `-${chatIdProp}` : ''}`
		);
		const restoreInputDraft = () => {
			if (!storageChatInput) return;
			try {
				const input = JSON.parse(storageChatInput);
				if (!$temporaryChatEnabled) {
					messageInput?.setText(input.prompt);
					files = input.files;
					selectedToolIds = input.selectedToolIds;
					webSearchEnabled = input.webSearchEnabled;
					deepSearchEnabled = input.deepSearchEnabled ?? false;
					learningEnabled = input.learningEnabled ?? false;
					fileGenerationEnabled = input.fileGenerationEnabled === true;
					stableDiffusionEnabled = input.stableDiffusionEnabled ?? false;
					musicGenerationEnabled = input.musicGenerationEnabled ?? false;
					videoGenerationEnabled = input.videoGenerationEnabled ?? false;
					model3dEnabled = input.model3dEnabled ?? false;
					model3dQuality = normalizeModel3dQuality(input.model3dQuality);
					videoGenerationModel = normalizeVideoGenerationModel(localStorage.getItem('neveai.videoModel') ?? input.videoGenerationModel);
					normalizeExclusiveFeatureToggles();
					thinkingExtendedEnabled = input.thinkingExtendedEnabled ?? thinkingExtendedEnabled;
				}
			} catch (e) {}
		};

		const loadedChatId = chatIdProp;
		const loaded = loadedChatId && await loadChat();
		if (chatIdProp !== loadedChatId) return;
		if (loaded) {
			loading = false;
			flushSync();
			await setDefaults();
			// Prepare passive drafts before measuring; queued sends retain their existing order.
			if (!sessionStorage.getItem(`chat-queue-${chatIdProp}`)) restoreInputDraft();
			// Paint the spinner between the hidden composer and message-list mounts.
			await new Promise<void>((resolve) => requestAnimationFrame(() => setTimeout(resolve, 0)));
			if (chatIdProp !== loadedChatId || $chatId !== loadedChatId) return;
			deferLoadedChatMessages = false;
			if (!(await prepareLoadedChatBottom(loadedChatId))) return;
			if (chatIdProp !== loadedChatId || $chatId !== loadedChatId) return;
			loadedChatViewportReady = true;

			await tick();

			// Restore queue from sessionStorage
			const storedQueueData = sessionStorage.getItem(`chat-queue-${chatIdProp}`);
			if (storedQueueData) {
				try {
					const restoredQueue = JSON.parse(storedQueueData);

					if (restoredQueue.length > 0) {
						sessionStorage.removeItem(`chat-queue-${chatIdProp}`);
						// Check if there are pending tasks (still generating)
						const hasPendingTask = taskIds !== null && taskIds.length > 0;
						if (!hasPendingTask) {
							// No pending tasks - process the queue
							files = restoredQueue.flatMap((m) => m.files);
							await tick();
							const combinedPrompt = restoredQueue.map((m) => m.prompt).join('\n\n');
							await submitPrompt(combinedPrompt, {
								features: restoredQueue.at(0)?.features ?? null,
								imageModeDisplay: restoredQueue.length === 1 ? restoredQueue[0].imageModeDisplay : undefined
							});
						} else {
							// Has pending tasks - show as queued (chatCompletedHandler will process)
							messageQueue = restoredQueue;
						}
					}
				} catch (e) {}
			}

			if (storedQueueData) restoreInputDraft();

			const chatInput = document.getElementById('chat-input');
			chatInput?.focus({ preventScroll: true });
		} else {
			await goto('/');
		}
	};

	const onSelect = async (e) => {
		const { type, data } = e;

		if (type === 'prompt') {
			// Handle prompt selection
			messageInput?.setText(data, async () => {
				if (!($settings?.insertSuggestionPrompt ?? false)) {
					await tick();
					submitPrompt(prompt);
				}
			});
		}
	};

	let newChatSelectionReady = false;
	let waitingForModelList = false;
	$: if (waitingForModelList && !chatIdProp && $models.length) restoreNewChatModels();
	$: if (selectedModels && (chatIdProp !== '' || (newChatSelectionReady && !$selectedFolder && !$page.url.searchParams.has('model') && !$page.url.searchParams.has('models')))) {
		saveSessionSelectedModels();
	}

	const saveSessionSelectedModels = () => {
		const selectedModelsString = JSON.stringify(selectedModels);
		if (!selectedModels.length || selectedModels.some((id) => !id)) {
			return;
		}
		sessionStorage.selectedModels = selectedModelsString;
		if (JSON.stringify($settings?.models) === selectedModelsString) return;
		// Auto-save last used model(s) to settings (replaces manual 'Set as default')
		const newSettings = { ...$settings, models: selectedModels };
		settings.set(newSettings);
		updateUserSettings(localStorage.token, { ui: newSettings }).catch(() => {});
		console.log('saveSessionSelectedModels', selectedModels, sessionStorage.selectedModels);
	};

	let oldSelectedModelIds = [''];
	$: if (JSON.stringify(selectedModelIds) !== JSON.stringify(oldSelectedModelIds)) {
		onSelectedModelIdsChange();
	}

	const onSelectedModelIdsChange = () => {
		resetInput();
		oldSelectedModelIds = structuredClone(selectedModelIds);
	};

	const resetInput = () => {
		selectedToolIds = [];
		webSearchEnabled = false;
		deepSearchEnabled = false;
		learningEnabled = false;
		fileGenerationEnabled = false;
		stableDiffusionEnabled = false;
		musicGenerationEnabled = false;
		videoGenerationEnabled = false;
		model3dEnabled = false;
		params = {};

		if (selectedModelIds.filter((id) => id).length > 0) {
			setDefaults();
		}
	};

	type ChatIntegrationId =
		| 'web_search'
		| 'deep_search'
		| 'guided_learning'
		| 'file_generation'
		| 'stable_diffusion'
		| 'music_generation'
		| 'video_generation'
		| 'model3d_generation';

	const normalizeExclusiveFeatureToggles = (preferred?: ChatIntegrationId) => {
		const enabledIntegrations: ChatIntegrationId[] = [
			fileGenerationEnabled ? 'file_generation' : null,
			webSearchEnabled ? 'web_search' : null,
			deepSearchEnabled ? 'deep_search' : null,
			learningEnabled ? 'guided_learning' : null,
			stableDiffusionEnabled ? 'stable_diffusion' : null,
			musicGenerationEnabled ? 'music_generation' : null,
			videoGenerationEnabled ? 'video_generation' : null,
			model3dEnabled ? 'model3d_generation' : null
		].filter(Boolean) as ChatIntegrationId[];

		if (enabledIntegrations.length > 0) {
			const keep =
				preferred && enabledIntegrations.includes(preferred)
					? preferred
					: enabledIntegrations.at(-1);

			webSearchEnabled = keep === 'web_search';
			deepSearchEnabled = keep === 'deep_search';
			learningEnabled = keep === 'guided_learning';
			fileGenerationEnabled = keep === 'file_generation';
			stableDiffusionEnabled = keep === 'stable_diffusion';
			musicGenerationEnabled = keep === 'music_generation';
			videoGenerationEnabled = keep === 'video_generation';
			model3dEnabled = keep === 'model3d_generation';
			selectedToolIds = [];
			return;
		}

		if (selectedToolIds.length > 1) {
			selectedToolIds = [selectedToolIds.at(-1)];
		}
	};

	const setNativeIntegration = (integration: ChatIntegrationId | null) => {
		webSearchEnabled = integration === 'web_search';
		deepSearchEnabled = integration === 'deep_search';
		learningEnabled = integration === 'guided_learning';
		fileGenerationEnabled = integration === 'file_generation';
		stableDiffusionEnabled = integration === 'stable_diffusion';
		musicGenerationEnabled = integration === 'music_generation';
		videoGenerationEnabled = integration === 'video_generation';
		model3dEnabled = integration === 'model3d_generation';
		selectedToolIds = [];
	};

	const setDefaults = async () => {
		if (!$tools) {
			tools.set(await getTools(localStorage.token));
		}
		if (selectedModels.length !== 1 && !atSelectedModel) {
			return;
		}

		const model = atSelectedModel ?? $models.find((m) => m.id === selectedModels[0]);
		if (model) {
			// Set Default Tools
			if (model?.info?.meta?.toolIds) {
				selectedToolIds = [
					...new Set(
						[...(model?.info?.meta?.toolIds ?? [])].filter((id) => $tools.find((t) => t.id === id))
					)
				];
			} else if ($settings?.tools) {
				selectedToolIds = $settings.tools;
			} else {
				selectedToolIds = selectedToolIds.filter((id) => !id.startsWith('direct_server:'));
			}

			// Set Default Features
			if (model?.info?.meta?.defaultFeatureIds) {
				deepSearchEnabled = Boolean(
					model.info.meta.defaultFeatureIds.includes('deep_search') &&
						$config?.features?.enable_web_search &&
						($user?.role === 'admin' || $user?.permissions?.features?.web_search)
				);

				if (
					model.info?.meta?.capabilities?.['web_search'] &&
					$config?.features?.enable_web_search &&
					($user?.role === 'admin' || $user?.permissions?.features?.web_search)
				) {
					webSearchEnabled = model.info.meta.defaultFeatureIds.includes('web_search');
				}

				learningEnabled = model.info.meta.defaultFeatureIds?.includes('guided_learning') ?? false;
				fileGenerationEnabled = model.info.meta.defaultFeatureIds.includes('file_generation');
				model3dEnabled = !!$config?.features?.enable_model3d_generation && $user?.role === 'admin' &&
					model.info.meta.defaultFeatureIds.includes('model3d_generation');

				if (
					$config?.features?.enable_stable_diffusion &&
					($user?.role === 'admin' || $user?.permissions?.features?.stable_diffusion)
				) {
					stableDiffusionEnabled =
						model.info.meta.defaultFeatureIds?.includes('stable_diffusion') ?? false;
				}

				if (
					$config?.features?.enable_music_generation &&
					($user?.role === 'admin' || $user?.permissions?.features?.music_generation)
				) {
					musicGenerationEnabled =
						model.info.meta.defaultFeatureIds?.includes('music_generation') ?? false;
				}

				if (
					$config?.features?.enable_video_generation &&
					($user?.role === 'admin' || $user?.permissions?.features?.video_generation)
				) {
					videoGenerationEnabled =
						model.info.meta.defaultFeatureIds?.includes('video_generation') ?? false;
				}
			}

			normalizeExclusiveFeatureToggles();

			// Auto-populate Chat Controls params from model settings
			// model.info.params is stripped by the backend for security; fetch full model via dedicated API
			if (Object.keys(params).length === 0) {
				try {
					const fullModel = await getModelById(localStorage.token, model.id);
					const modelParams = fullModel?.params ?? {};
					const samplingKeys = [
						'system',
						'temperature',
						'top_p',
						'top_k',
						'min_p',
						'max_tokens',
						'repeat_penalty',
						'frequency_penalty',
						'presence_penalty',
						'mirostat',
						'mirostat_eta',
						'mirostat_tau',
						'seed',
						'stop',
						'xtc_threshold',
						'xtc_probability',
						'dry_multiplier',
						'dry_allowed_length',
						'dry_base',
						'reasoning_tags',
						'num_ctx'
					];
					const populated: Record<string, any> = {};
					for (const key of samplingKeys) {
						const v = (modelParams as any)[key];
						if (v !== undefined && v !== null && v !== '') {
							populated[key] = v;
						}
					}
					if (Object.keys(populated).length > 0) {
						params = { ...params, ...populated };
					}
				} catch (_) {
					// Base Ollama/OpenAI models have no custom model entry — skip silently
				}
			}
		}
	};

	const showMessage = async (message, scroll = true) => {
		const _chatId = JSON.parse(JSON.stringify($chatId));
		let _messageId = JSON.parse(JSON.stringify(message.id));

		let messageChildrenIds = [];
		if (_messageId === null) {
			messageChildrenIds = Object.keys(history.messages).filter(
				(id) => history.messages[id].parentId === null
			);
		} else {
			messageChildrenIds = history.messages[_messageId].childrenIds;
		}

		while (messageChildrenIds.length !== 0) {
			_messageId = messageChildrenIds.at(-1);
			messageChildrenIds = history.messages[_messageId].childrenIds;
		}

		history.currentId = _messageId;

		await tick();

		if (($settings?.scrollOnBranchChange ?? true) && scroll) {
			const messageElement = document.getElementById(`message-${message.id}`);
			if (messageElement) {
				messageElement.scrollIntoView({ behavior: 'smooth', block: 'start' });
			}
		}

		await tick();
		await tick();
		await tick();

		saveChatHandler(_chatId, history);
	};

	const terminalEventHandler = (type: string, data: any) => {
		if (type === 'terminal:display_file') {
			if (!data?.path) return;
			displayFileHandler(data.path, { showControls, showFileNavPath });
		} else if (type === 'terminal:write_file' || type === 'terminal:replace_file_content') {
			if (!data?.path) return;
			showFileNavDir.set(data.path);
		} else if (type === 'terminal:run_command') {
			showFileNavDir.set('/');
		}
	};

	const chatEventHandler = async (event, cb) => {
		if (event.chat_id === $chatId) {
			const type = event?.data?.type ?? null;
			const data = event?.data?.data ?? null;

			// Skip tick() for high-frequency streaming events to prevent backlog
			if (type !== 'chat:completion' && type !== 'chat:message:delta' && type !== 'message') {
				await tick();
			}

			let message = history.messages[event.message_id];

			if (message) {
				if (type === 'status') {
					if (message?.statusHistory) {
						const lastStatus = message.statusHistory.at(-1);
						if (
						['stable_diffusion', 'video_generation', 'model3d_generation'].includes(data?.action) &&
							lastStatus?.action === data?.action &&
							lastStatus?.done !== true &&
							(data?.progress !== undefined || lastStatus?.description === data?.description)
						) {
							message.statusHistory[message.statusHistory.length - 1] = data;
						} else {
							message.statusHistory.push(data);
						}
					} else {
						message.statusHistory = [data];
					}
					history.messages[event.message_id] = message;
				} else if (type === 'chat:completion') {
					chatCompletionEventHandler(data, message, event.chat_id);
					return; // handled by chatCompletionEventHandler
				} else if (type === 'chat:tasks:cancel') {
					taskIds = null;
					const responseMessage = history.messages[history.currentId];
					// Set all response messages to done
					for (const messageId of history.messages[responseMessage.parentId].childrenIds) {
						history.messages[messageId].done = true;
						releaseGeneratingMessageAnchor(messageId);
					}
				} else if (type === 'chat:message:delta' || type === 'message') {
					// Buffer content outside Svelte proxy to avoid reactive cascade per token
					if (!_contentBuffers.has(event.message_id)) {
						_contentBuffers.set(event.message_id, message.content ?? '');
					}
					_contentBuffers.set(
						event.message_id,
						_contentBuffers.get(event.message_id) + data.content
					);
					startContentFlush();
					return; // handled by content buffer flush
				} else if (type === 'chat:message' || type === 'replace') {
					message.content = data.content;
				} else if (type === 'chat:message:files' || type === 'files') {
					message.files = data.files;
				} else if (type === 'chat:message:embeds' || type === 'embeds') {
					message.embeds = data.embeds;
				} else if (type === 'chat:message:error') {
					if (typeof data?.error?.content === 'string') {
						data.error.content = normalizeContextSizeErrorMessage(data.error.content);
					}
					message.error = data.error;
				} else if (type === 'chat:message:favorite') {
					// Update message favorite status
					message.favorite = data.favorite;
				} else if (type === 'chat:tags') {
					chat = await getChatById(localStorage.token, $chatId);
					allTags.set(await getAllTags(localStorage.token));
				} else if (type === 'source' || type === 'citation') {
					if (data?.type === 'code_execution') {
						// Code execution; update existing code execution by ID, or add new one.
						if (!message?.code_executions) {
							message.code_executions = [];
						}

						const existingCodeExecutionIndex = message.code_executions.findIndex(
							(execution) => execution.id === data.id
						);

						if (existingCodeExecutionIndex !== -1) {
							message.code_executions[existingCodeExecutionIndex] = data;
						} else {
							message.code_executions.push(data);
						}

						message.code_executions = message.code_executions;
					} else {
						// Regular source.
						if (message?.sources) {
							message.sources.push(data);
						} else {
							message.sources = [data];
						}
					}
				} else if (type === 'notification') {
					const toastType = data?.type ?? 'info';
					const toastContent = data?.content ?? '';

					if (toastType === 'success') {
						toast.success(toastContent);
					} else if (toastType === 'error') {
						toast.error(toastContent);
					} else if (toastType === 'warning') {
						toast.warning(toastContent);
					} else {
						toast.info(toastContent);
					}
				} else if (type === 'confirmation') {
					eventCallback = cb;

					eventConfirmationInput = false;
					showEventConfirmation = true;

					eventConfirmationTitle = data.title;
					eventConfirmationMessage = data.message;
				} else if (type === 'execute') {
					eventCallback = cb;

					try {
						// Use Function constructor to evaluate code in a safer way
						const asyncFunction = new Function(`return (async () => { ${data.code} })()`);
						const result = await asyncFunction(); // Await the result of the async function

						if (cb) {
							cb(result);
						}
					} catch (error) {
						console.error('Error executing code:', error);
					}
				} else if (type === 'input') {
					eventCallback = cb;

					eventConfirmationInput = true;
					showEventConfirmation = true;

					eventConfirmationTitle = data.title;
					eventConfirmationMessage = data.message;
					eventConfirmationInputPlaceholder = data.placeholder;
					eventConfirmationInputValue = data?.value ?? '';
					eventConfirmationInputType = data?.type ?? '';
				} else if (type.startsWith('terminal:')) {
					terminalEventHandler(type, data);
				} else {
					console.log('Unknown message type', data);
				}

				// Skip reactive trigger for chat:completion — handled by chatCompletionEventHandler with RAF throttling
				if (type !== 'chat:completion') {
					history.messages[event.message_id] = message;
				}
			}
		}
	};

	const onMessageHandler = async (event: {
		origin: string;
		data: { type: string; text: string };
	}) => {
		if (event.origin !== window.origin) {
			return;
		}

		if (event.data.type === 'action:submit') {
			console.debug(event.data.text);

			if (prompt !== '') {
				await tick();
				submitPrompt(prompt);
			}
		}

		// Replace with your iframe's origin
		if (event.data.type === 'input:prompt') {
			console.debug(event.data.text);

			const inputElement = document.getElementById('chat-input');

			if (inputElement) {
				messageInput?.setText(event.data.text);
				inputElement.focus();
			}
		}

		if (event.data.type === 'input:prompt:submit') {
			console.debug(event.data.text);

			if (event.data.text !== '') {
				await tick();
				submitPrompt(event.data.text);
			}
		}
	};

	const savedModelIds = async () => {
		if (
			$selectedFolder &&
			selectedModels.filter((modelId) => modelId !== '').length > 0 &&
			JSON.stringify($selectedFolder?.data?.model_ids) !== JSON.stringify(selectedModels)
		) {
			const res = await updateFolderById(localStorage.token, $selectedFolder.id, {
				data: {
					model_ids: selectedModels
				}
			});
		}
	};

	$: if (selectedModels !== null) {
		savedModelIds();
	}

	const stopAudio = () => {
		try {
			speechSynthesis.cancel();
			$audioQueue?.stop();
		} catch {}
	};

	let stopChatRenderDebug: (() => void) | null = null;

	const startChatRenderDebug = () => {
		if (localStorage.getItem('NEVE_CHAT_RENDER_DEBUG') !== '1') {
			return null;
		}

		const debugPrefix = '[NEVE_CHAT_RENDER_DEBUG]';
		const root = document.documentElement;
		const style = document.createElement('style');
		const panel = document.createElement('div');
		const observedElements = new Map<Element, { label: string; width: number; height: number }>();
		const displayLines: string[] = [];
		const reportLines: string[] = [];
		let refreshFrame: ReturnType<typeof requestAnimationFrame> | null = null;
		let scrollElement: HTMLElement | null = null;
		let lastScrollTop = 0;
		let scrollFrame: ReturnType<typeof requestAnimationFrame> | null = null;
		let scrollAttachTimer: ReturnType<typeof setInterval> | null = null;
		let performanceObserver: any = null;
		let captureFrame: ReturnType<typeof requestAnimationFrame> | null = null;
		let captureUntil = 0;
		let captureLastKey = '';
		let originalScrollIntoView: any = null;
		let originalScrollTo: any = null;
		let wheelSequence = 0;

		const formatNumber = (value: number) => Math.round(value * 10) / 10;
		const formatRect = (rect?: DOMRect | DOMRectReadOnly | null) => {
			if (!rect) return null;
			return {
				x: formatNumber(rect.x),
				y: formatNumber(rect.y),
				width: formatNumber(rect.width),
				height: formatNumber(rect.height),
				top: formatNumber(rect.top),
				right: formatNumber(rect.right),
				bottom: formatNumber(rect.bottom),
				left: formatNumber(rect.left)
			};
		};
		const getElementPath = (element: Element | null) => {
			if (!element) return null;
			const parts: string[] = [];
			let current: Element | null = element;

			for (let index = 0; current && index < 7; index += 1) {
				let part = current.tagName.toLowerCase();
				if (current.id) {
					part += `#${current.id}`;
				} else {
					const classes = [...current.classList].slice(0, 4);
					if (classes.length > 0) {
						part += `.${classes.join('.')}`;
					}
				}
				parts.unshift(part);
				current = current.parentElement;
			}

			return parts.join(' > ');
		};
		const getTextSnippet = (element: Element | null) => {
			const text = element?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
			return text.length > 100 ? `${text.slice(0, 100)}...` : text;
		};
		const getElementDebugInfo = (element: Element | null) => {
			if (!element) return null;
			const rect = element.getBoundingClientRect();
			const style = element instanceof HTMLElement ? getComputedStyle(element) : null;

			return {
				label: getElementLabel(element),
				path: getElementPath(element),
				rect: formatRect(rect),
				className: element.className?.toString?.() ?? '',
				text: getTextSnippet(element),
				scrollTop: element instanceof HTMLElement ? formatNumber(element.scrollTop) : undefined,
				scrollHeight:
					element instanceof HTMLElement ? formatNumber(element.scrollHeight) : undefined,
				clientHeight:
					element instanceof HTMLElement ? formatNumber(element.clientHeight) : undefined,
				style: style
					? {
							display: style.display,
							position: style.position,
							overflow: `${style.overflowX}/${style.overflowY}`,
							overflowAnchor: style.overflowAnchor,
							transform: style.transform,
							contain: style.contain,
							contentVisibility: style.contentVisibility,
							willChange: style.willChange
						}
					: undefined
			};
		};
		const elementFromRect = (rect?: DOMRect | DOMRectReadOnly | null) => {
			if (!rect || rect.width <= 0 || rect.height <= 0) return null;
			const x = Math.min(window.innerWidth - 1, Math.max(0, rect.left + rect.width / 2));
			const y = Math.min(window.innerHeight - 1, Math.max(0, rect.top + rect.height / 2));
			return document.elementFromPoint(x, y);
		};
		const getScrollDebugMetrics = (element: HTMLElement | null) => {
			if (!element) return null;
			const maxScrollTop = Math.max(0, element.scrollHeight - element.clientHeight);
			const scrollBottom = element.scrollTop + element.clientHeight;
			const bottomGap = maxScrollTop - element.scrollTop;

			return {
				scrollTop: formatNumber(element.scrollTop),
				clientHeight: formatNumber(element.clientHeight),
				scrollHeight: formatNumber(element.scrollHeight),
				scrollBottom: formatNumber(scrollBottom),
				maxScrollTop: formatNumber(maxScrollTop),
				bottomGap: formatNumber(bottomGap),
				atBottom: Math.abs(bottomGap) <= 1,
				overscroll: formatNumber(element.scrollTop - maxScrollTop)
			};
		};
		const getBottomContentDebugInfo = (container: HTMLElement | null) => {
			if (!container) return null;

			const containerRect = container.getBoundingClientRect();
			const directChildren = [...container.children].slice(-6).map((child) => ({
				label: getElementLabel(child),
				rect: formatRect(child.getBoundingClientRect()),
				text: getTextSnippet(child)
			}));
			const messages = [...container.querySelectorAll('[id^="message-"]')]
				.slice(-6)
				.map((message) => {
					const rect = message.getBoundingClientRect();
					return {
						label: getElementLabel(message),
						rect: formatRect(rect),
						distanceToContainerBottom: formatNumber(containerRect.bottom - rect.bottom),
						text: getTextSnippet(message)
					};
				});
			const bottomElement = document.elementFromPoint(
				Math.min(window.innerWidth - 1, Math.max(0, containerRect.left + containerRect.width / 2)),
				Math.min(window.innerHeight - 1, Math.max(0, containerRect.bottom - 4))
			);

			return {
				containerRect: formatRect(containerRect),
				bottomElement: getElementDebugInfo(bottomElement),
				directChildren,
				messages
			};
		};
		const getDebugSnapshot = () => {
			const messagesElement = document.getElementById('messages-container');
			const inputElement = document.getElementById('message-input-container');
			const messagesHTMLElement = messagesElement instanceof HTMLElement ? messagesElement : null;
			const currentMessageElement = history?.currentId
				? document.getElementById(`message-${history.currentId}`)
				: null;

			return {
				time: formatNumber(performance.now()),
				url: location.pathname,
				userAgent: navigator.userAgent,
				devicePixelRatio: window.devicePixelRatio,
				viewport: {
					inner: `${window.innerWidth}x${window.innerHeight}`,
					documentElement: `${document.documentElement.clientWidth}x${document.documentElement.clientHeight}`,
					visual: window.visualViewport
						? {
								width: formatNumber(window.visualViewport.width),
								height: formatNumber(window.visualViewport.height),
								offsetTop: formatNumber(window.visualViewport.offsetTop),
								offsetLeft: formatNumber(window.visualViewport.offsetLeft),
								scale: formatNumber(window.visualViewport.scale)
							}
						: null
				},
				state: {
					autoScroll,
					anchoredGeneratingMessageId,
					showScrollToBottomButton,
					generationBottomSpacerHeight,
					generating,
					currentId: history?.currentId
				},
				messagesContainer: getElementDebugInfo(messagesElement),
				messagesScroll: getScrollDebugMetrics(messagesHTMLElement),
				bottomContent: getBottomContentDebugInfo(messagesHTMLElement),
				input: getElementDebugInfo(inputElement),
				currentMessage: getElementDebugInfo(currentMessageElement),
				activeElement: getElementDebugInfo(document.activeElement)
			};
		};
		const getDebugReport = () => reportLines.join('\n');
		const updatePanel = () => {
			panel.textContent = [
				'Neve render debug ON',
				'Copiar: copyNeveChatRenderDebug()',
				'Limpar: clearNeveChatRenderDebug()',
				'Capturar frames: captureNeveChatRenderDebug(5000)',
				'Snapshot: snapshotNeveChatRenderDebug()',
				'Probe fundo: probeNeveChatBottomDebug()',
				'',
				...displayLines
			].join('\n');
		};
		const serializeDebugData = (data: unknown) => {
			if (data === undefined || data === null) return '';
			try {
				return JSON.stringify(data, (_key, value) => {
					if (value instanceof Element) {
						return getElementDebugInfo(value);
					}
					if (value instanceof Window || value instanceof Document) {
						return '[document]';
					}
					return value;
				});
			} catch {
				return String(data);
			}
		};
		const snapshotDebugReport = () => {
			const snapshot = getDebugSnapshot();
			pushLine('snapshot', snapshot);
			return snapshot;
		};
		const probeBottomDebugReport = () => {
			const frames = new Set([1, 2, 4, 8, 16, 32]);
			let frame = 0;
			pushLine('bottom-probe start', getDebugSnapshot());

			const run = () => {
				frame += 1;
				if (frames.has(frame)) {
					pushLine(`bottom-probe frame:${frame}`, getDebugSnapshot());
				}

				if (frame < 32) {
					requestAnimationFrame(run);
				} else {
					pushLine('bottom-probe finished', getDebugSnapshot());
				}
			};

			requestAnimationFrame(run);
			return getDebugSnapshot();
		};
		const stopFrameCapture = () => {
			captureUntil = 0;
			captureLastKey = '';
			if (captureFrame) {
				cancelAnimationFrame(captureFrame);
				captureFrame = null;
			}
			pushLine('frame capture stopped');
		};
		const startFrameCapture = (durationMs = 5000) => {
			captureUntil = performance.now() + Number(durationMs || 5000);
			captureLastKey = '';
			if (captureFrame) {
				cancelAnimationFrame(captureFrame);
			}

			const run = () => {
				const snapshot = getDebugSnapshot();
				const key = JSON.stringify({
					viewport: snapshot.viewport,
					state: snapshot.state,
					messagesContainer: snapshot.messagesContainer?.rect,
					messagesScroll: snapshot.messagesScroll,
					messagesScrollTop: snapshot.messagesContainer?.scrollTop,
					messagesScrollHeight: snapshot.messagesContainer?.scrollHeight,
					input: snapshot.input?.rect,
					currentMessage: snapshot.currentMessage?.rect
				});

				if (key !== captureLastKey) {
					captureLastKey = key;
					pushLine('frame', snapshot);
				}

				if (performance.now() < captureUntil) {
					captureFrame = requestAnimationFrame(run);
				} else {
					captureFrame = null;
					pushLine('frame capture finished');
				}
			};

			pushLine(`frame capture started ${durationMs}ms`);
			captureFrame = requestAnimationFrame(run);
			return 'capturing';
		};
		const copyDebugReport = async () => {
			const report = getDebugReport();
			try {
				await navigator.clipboard.writeText(report);
				console.log(debugPrefix, 'debug report copied');
				return report;
			} catch {
				console.log(debugPrefix, 'debug report copy failed; returning report text');
				return report;
			}
		};
		const clearDebugReport = () => {
			displayLines.length = 0;
			reportLines.length = 0;
			updatePanel();
			console.log(debugPrefix, 'debug report cleared');
		};

		const pushLine = (message: string, data?: unknown) => {
			const timestamp = new Date().toLocaleTimeString('pt-BR', { hour12: false });
			const line = `${timestamp} ${message}`;
			const serializedData = serializeDebugData(data);
			const reportLine = serializedData ? `${line} ${serializedData}` : line;
			displayLines.push(line);
			reportLines.push(reportLine);
			while (displayLines.length > 16) {
				displayLines.shift();
			}
			while (reportLines.length > 5000) {
				reportLines.shift();
			}
			updatePanel();
			console.log(debugPrefix, message, data ?? '');
		};

		const flashElement = (element: Element) => {
			if (!(element instanceof HTMLElement)) return;
			element.classList.add('neve-chat-render-debug-flash');
			window.setTimeout(() => {
				element.classList.remove('neve-chat-render-debug-flash');
			}, 180);
		};

		const getElementLabel = (element: Element) => {
			if (element.id === 'message-input-container') return '#message-input-container';
			if (element.id === 'messages-container') return '#messages-container';
			if (element.id?.startsWith('message-'))
				return `message:${element.id.replace('message-', '')}`;
			if (element.matches('pre')) return 'codeblock:<pre>';
			if (element.matches('pre code')) return 'codeblock:<code>';
			if (element.classList.contains('markdown-prose')) return 'markdown-prose';
			if (element.classList.contains('chat-assistant')) return 'chat-assistant';
			if (element.classList.contains('chat-user')) return 'chat-user';
			if (element.className?.toString().includes('language-')) return 'codeblock:language';
			if (element.classList.contains('hljs')) return 'codeblock:hljs';
			return element.tagName.toLowerCase();
		};

		const observeElement = (element: Element) => {
			const rect = element.getBoundingClientRect();
			if (rect.width === 0 && rect.height === 0) return;
			if (observedElements.has(element)) return;

			observedElements.set(element, {
				label: getElementLabel(element),
				width: formatNumber(rect.width),
				height: formatNumber(rect.height)
			});
			resizeObserver.observe(element);
		};

		const refreshObservedElements = () => {
			refreshFrame = null;
			const targets = document.querySelectorAll(
				[
					'#messages-container',
					'[id^="message-"]',
					'.markdown-prose',
					'.chat-assistant',
					'.chat-user',
					'pre',
					'pre code',
					'.hljs',
					'[class*="language-"]'
				].join(',')
			);
			targets.forEach(observeElement);
		};

		const scheduleRefreshObservedElements = () => {
			if (refreshFrame) return;
			refreshFrame = requestAnimationFrame(refreshObservedElements);
		};

		const onScroll = () => {
			if (!scrollElement || scrollFrame) return;
			scrollFrame = requestAnimationFrame(() => {
				scrollFrame = null;
				if (!scrollElement) return;
				const nextScrollTop = formatNumber(scrollElement.scrollTop);
				const delta = formatNumber(nextScrollTop - lastScrollTop);
				if (Math.abs(delta) >= 1) {
					pushLine(`scrollTop ${lastScrollTop} -> ${nextScrollTop} (delta ${delta})`, {
						scroll: getScrollDebugMetrics(scrollElement),
						bottomContent: getBottomContentDebugInfo(scrollElement)
					});
					lastScrollTop = nextScrollTop;
				}
			});
		};
		const logNearBottomWheelFrames = (sequence: number) => {
			const frames = new Set([1, 2, 4, 8, 16]);
			let frame = 0;

			const run = () => {
				frame += 1;
				if (sequence !== wheelSequence) return;

				if (frames.has(frame)) {
					pushLine(`wheel-bottom frame:${frame}`, getDebugSnapshot());
				}

				if (frame < 16) {
					requestAnimationFrame(run);
				}
			};

			requestAnimationFrame(run);
		};
		const onWheel = (event: WheelEvent) => {
			if (!scrollElement) return;

			const metrics = getScrollDebugMetrics(scrollElement);
			if (!metrics || Math.abs(event.deltaY) < 0.5) return;

			const nearBottom = metrics.bottomGap <= 48;
			if (!nearBottom) return;

			wheelSequence += 1;
			const sequence = wheelSequence;
			pushLine(event.deltaY > 0 ? 'wheel-down near-bottom' : 'wheel-up near-bottom', {
				deltaX: formatNumber(event.deltaX),
				deltaY: formatNumber(event.deltaY),
				deltaMode: event.deltaMode,
				cancelable: event.cancelable,
				defaultPrevented: event.defaultPrevented,
				scroll: metrics,
				bottomContent: getBottomContentDebugInfo(scrollElement)
			});
			logNearBottomWheelFrames(sequence);
		};

		const attachScrollDebug = () => {
			const nextScrollElement = document.getElementById('messages-container') as HTMLElement | null;
			if (!nextScrollElement || nextScrollElement === scrollElement) return;

			if (scrollElement) {
				scrollElement.removeEventListener('scroll', onScroll);
				scrollElement.removeEventListener('wheel', onWheel);
			}
			scrollElement = nextScrollElement;
			lastScrollTop = formatNumber(scrollElement.scrollTop);
			scrollElement.addEventListener('scroll', onScroll, { passive: true });
			scrollElement.addEventListener('wheel', onWheel, { passive: true });
			pushLine(`attached scroll observer at ${lastScrollTop}`);
		};

		const resizeObserver = new ResizeObserver((entries) => {
			for (const entry of entries) {
				const previous = observedElements.get(entry.target);
				if (!previous) continue;

				const width = formatNumber(entry.contentRect.width);
				const height = formatNumber(entry.contentRect.height);
				const widthDelta = formatNumber(width - previous.width);
				const heightDelta = formatNumber(height - previous.height);
				if (Math.abs(widthDelta) < 1 && Math.abs(heightDelta) < 1) continue;

				observedElements.set(entry.target, { ...previous, width, height });
				flashElement(entry.target);
				pushLine(
					`resize ${previous.label}: ${previous.width}x${previous.height} -> ${width}x${height}`,
					{
						widthDelta,
						heightDelta,
						element: getElementDebugInfo(entry.target)
					}
				);
			}
		});

		const mutationObserver = new MutationObserver((mutations) => {
			const added: unknown[] = [];
			const removed: unknown[] = [];
			for (const mutation of mutations) {
				mutation.addedNodes.forEach((node) => {
					if (node instanceof Element && added.length < 8) {
						if (
							node.id?.startsWith('message-') ||
							node.id === 'messages-container' ||
							node.matches?.('pre, pre code, .markdown-prose, .chat-assistant, .chat-user')
						) {
							added.push(getElementDebugInfo(node));
						}
					}
				});
				mutation.removedNodes.forEach((node) => {
					if (node instanceof Element && removed.length < 8) {
						if (
							node.id?.startsWith('message-') ||
							node.id === 'messages-container' ||
							node.matches?.('pre, pre code, .markdown-prose, .chat-assistant, .chat-user')
						) {
							removed.push({
								label: getElementLabel(node),
								path: getElementPath(node),
								className: node.className?.toString?.() ?? '',
								text: getTextSnippet(node)
							});
						}
					}
				});
			}

			if (added.length > 0 || removed.length > 0) {
				pushLine(`mutation added:${added.length} removed:${removed.length}`, { added, removed });
			}
			scheduleRefreshObservedElements();
			attachScrollDebug();
		});

		root.classList.add('neve-chat-render-debug');
		style.id = 'neve-chat-render-debug-style';
		style.textContent = `
			html.neve-chat-render-debug #messages-container {
				outline: 2px solid rgba(56, 189, 248, 0.95) !important;
				outline-offset: -2px !important;
			}
			html.neve-chat-render-debug [id^="message-"] {
				outline: 1px dashed rgba(245, 158, 11, 0.95) !important;
				outline-offset: 2px !important;
			}
			html.neve-chat-render-debug .markdown-prose {
				outline: 1px solid rgba(34, 197, 94, 0.75) !important;
				outline-offset: 4px !important;
			}
			html.neve-chat-render-debug pre,
			html.neve-chat-render-debug pre code,
			html.neve-chat-render-debug [class*="language-"] {
				outline: 2px solid rgba(236, 72, 153, 0.75) !important;
				outline-offset: -2px !important;
			}
			html.neve-chat-render-debug .neve-chat-render-debug-flash {
				box-shadow: 0 0 0 3px rgba(239, 68, 68, 0.9) !important;
			}
			#neve-chat-render-debug-panel {
				position: fixed;
				right: 12px;
				bottom: 12px;
				z-index: 2147483647;
				width: min(520px, calc(100vw - 24px));
				height: min(42vh, 420px);
				overflow: hidden;
				padding: 10px 12px;
				border-radius: 8px;
				border: 1px solid rgba(255, 255, 255, 0.18);
				background: rgba(10, 10, 10, 0.88);
				color: #f8fafc;
				font: 11px/1.35 ui-monospace, SFMono-Regular, Consolas, monospace;
				white-space: pre-wrap;
				pointer-events: none;
				box-shadow: 0 12px 40px rgba(0, 0, 0, 0.35);
			}
		`;
		panel.id = 'neve-chat-render-debug-panel';
		document.head.appendChild(style);
		document.body.appendChild(panel);
		(window as any).__NEVE_CHAT_RENDER_DEBUG_LOGS = reportLines;
		(window as any).copyNeveChatRenderDebug = copyDebugReport;
		(window as any).clearNeveChatRenderDebug = clearDebugReport;
		(window as any).snapshotNeveChatRenderDebug = snapshotDebugReport;
		(window as any).probeNeveChatBottomDebug = probeBottomDebugReport;
		(window as any).captureNeveChatRenderDebug = startFrameCapture;
		(window as any).stopNeveChatRenderDebugCapture = stopFrameCapture;

		try {
			originalScrollIntoView = (Element.prototype as any).scrollIntoView;
			(Element.prototype as any).scrollIntoView = function (arg?: unknown) {
				const element = this as Element;
				if (
					element.id === 'messages-container' ||
					element.id?.startsWith('message-') ||
					element.closest?.('#messages-container')
				) {
					pushLine('scrollIntoView called', {
						arg,
						target: getElementDebugInfo(element),
						stack: new Error().stack?.split('\n').slice(1, 7)
					});
				}
				return originalScrollIntoView.call(this, arg as any);
			};
		} catch (error) {
			pushLine('scrollIntoView patch failed', error);
		}

		try {
			originalScrollTo = (HTMLElement.prototype as any).scrollTo;
			(HTMLElement.prototype as any).scrollTo = function (...args: unknown[]) {
				const element = this as HTMLElement;
				if (element.id === 'messages-container') {
					pushLine('scrollTo called', {
						args,
						target: getElementDebugInfo(element),
						stack: new Error().stack?.split('\n').slice(1, 7)
					});
				}
				return originalScrollTo.apply(this, args as any);
			};
		} catch (error) {
			pushLine('scrollTo patch failed', error);
		}

		mutationObserver.observe(document.body, { childList: true, subtree: true });
		scheduleRefreshObservedElements();
		attachScrollDebug();
		scrollAttachTimer = setInterval(attachScrollDebug, 500);

		try {
			const PerformanceObserverConstructor = (window as any).PerformanceObserver;
			if (PerformanceObserverConstructor?.supportedEntryTypes?.includes('layout-shift')) {
				performanceObserver = new PerformanceObserverConstructor((list) => {
					for (const entry of list.getEntries()) {
						if (entry.hadRecentInput || entry.value < 0.001) continue;
						const sources = (entry.sources ?? []).map((source) => {
							const node =
								source.node ??
								elementFromRect(source.currentRect) ??
								elementFromRect(source.previousRect);
							return {
								previousRect: formatRect(source.previousRect),
								currentRect: formatRect(source.currentRect),
								node: getElementDebugInfo(node),
								probePrevious: getElementDebugInfo(elementFromRect(source.previousRect)),
								probeCurrent: getElementDebugInfo(elementFromRect(source.currentRect))
							};
						});
						pushLine(`layout-shift ${entry.value.toFixed(4)}`, {
							value: entry.value,
							sources,
							snapshot: getDebugSnapshot()
						});
					}
				});
				performanceObserver.observe({ type: 'layout-shift', buffered: true });
			}
		} catch (error) {
			console.warn(debugPrefix, 'layout-shift observer unavailable', error);
		}

		pushLine('debug started');
		snapshotDebugReport();

		return () => {
			root.classList.remove('neve-chat-render-debug');
			stopFrameCapture();
			resizeObserver.disconnect();
			mutationObserver.disconnect();
			performanceObserver?.disconnect?.();
			if (originalScrollIntoView) {
				(Element.prototype as any).scrollIntoView = originalScrollIntoView;
			}
			if (originalScrollTo) {
				(HTMLElement.prototype as any).scrollTo = originalScrollTo;
			}
			if (scrollElement) {
				scrollElement.removeEventListener('scroll', onScroll);
				scrollElement.removeEventListener('wheel', onWheel);
			}
			if (scrollAttachTimer) {
				clearInterval(scrollAttachTimer);
			}
			if (refreshFrame) {
				cancelAnimationFrame(refreshFrame);
			}
			if (scrollFrame) {
				cancelAnimationFrame(scrollFrame);
			}
			style.remove();
			panel.remove();
			delete (window as any).__NEVE_CHAT_RENDER_DEBUG_LOGS;
			delete (window as any).copyNeveChatRenderDebug;
			delete (window as any).clearNeveChatRenderDebug;
			delete (window as any).snapshotNeveChatRenderDebug;
			delete (window as any).probeNeveChatBottomDebug;
			delete (window as any).captureNeveChatRenderDebug;
			delete (window as any).stopNeveChatRenderDebugCapture;
			console.log(debugPrefix, 'debug stopped');
		};
	};

	onMount(() => {
		const storedImageQuality = localStorage.getItem('neveai.imageQuality');
		if (storedImageQuality === 'qwen_image_2_2_experimental') {
			const retiredResolution = localStorage.getItem('neveai.imageResolution.neve_image_2_2');
			if (retiredResolution && !localStorage.getItem('neveai.imageResolution.neve_image_2_1')) {
				localStorage.setItem('neveai.imageResolution.neve_image_2_1', retiredResolution);
			}
		}
		localStorage.removeItem('neveai.imageResolution.neve_image_2_2');
		const savedImageQuality =
			storedImageQuality === 'qwen_image_2_2_experimental' ? 'qwen_image_2_1_official' : storedImageQuality === 'qwen_image_2_1' ? 'qwen_image_2s' : storedImageQuality === 'neve_image' ? 'qwen_image_2s' : storedImageQuality;
		stableDiffusionQuality = [
			'qwen_image_2s',
			'qwen_image_2_1_official'
		].includes(savedImageQuality ?? '')
			? (savedImageQuality as typeof stableDiffusionQuality)
			: 'qwen_image_2s';
		if (storedImageQuality !== stableDiffusionQuality) {
			localStorage.setItem('neveai.imageQuality', stableDiffusionQuality);
		}
		localStorage.removeItem('neveai.image2Mode');
		stableDiffusionStyle = 'none';
		localStorage.removeItem('neveai.imageStyle');
		localStorage.removeItem('neveai.imageResolution.neve_image_1_4');
		const legacyImageResolution = localStorage.getItem('neveai.imageResolution');
		const imageResolutionKeys = [
			'neveai.imageResolution.neve_image_2',
			'neveai.imageResolution.neve_image_2_1'
		];
		const legacyQwenImageResolution =
			localStorage.getItem(`neveai.imageResolution.${stableDiffusionQuality}`) ??
			localStorage.getItem('neveai.imageResolution.qwen_image_2_1') ??
			localStorage.getItem('neveai.imageResolution.qwen_image_2s');
		if (['1:1', '16:9', '9:16', '4:3', '3:4'].includes(legacyImageResolution ?? '')) {
			if (!localStorage.getItem(imageResolutionKeys[0])) {
				localStorage.setItem(imageResolutionKeys[0], legacyImageResolution!);
			}
		}
		const migratedQwenImageResolution = ['1:1', '16:9', '9:16', '4:3', '3:4'].includes(
			legacyQwenImageResolution ?? ''
		)
			? legacyQwenImageResolution
			: legacyImageResolution;
		if (
			['1:1', '16:9', '9:16', '4:3', '3:4'].includes(migratedQwenImageResolution ?? '') &&
			!localStorage.getItem(imageResolutionKeys[0])
		) {
			localStorage.setItem(imageResolutionKeys[0], migratedQwenImageResolution!);
		}
		localStorage.removeItem('neveai.imageResolution');
		localStorage.removeItem('neveai.imageResolution.qwen_image_2_1');
		localStorage.removeItem('neveai.imageResolution.qwen_image_2s');
		const activeImageResolutionKey =
			stableDiffusionQuality === 'qwen_image_2s'
				? imageResolutionKeys[0]
				: stableDiffusionQuality === 'qwen_image_2_1_official'
					? imageResolutionKeys[1]
					: null;
		const savedImageResolution = activeImageResolutionKey
			? localStorage.getItem(activeImageResolutionKey)
			: null;
		stableDiffusionResolution = ['1:1', '16:9', '9:16', '4:3', '3:4'].includes(
			savedImageResolution ?? ''
		)
			? (savedImageResolution as typeof stableDiffusionResolution)
			: '1:1';
		videoGenerationModel = normalizeVideoGenerationModel(localStorage.getItem('neveai.videoModel'));
		videoGenerationResolution = normalizeVideoResolution(localStorage.getItem('neveai.videoResolution'));
		videoGenerationDuration = normalizeVideoDuration(localStorage.getItem('neveai.videoDuration'));
		videoGenerationAspectRatio =
			localStorage.getItem('neveai.videoAspectRatio') === '9:16' ? '9:16' : '16:9';
		videoPreferencesReady = true;
		loading = true;
		console.log('mounted');
		stopChatRenderDebug = startChatRenderDebug();
		window.addEventListener('message', onMessageHandler);
		$socket?.on('events', chatEventHandler);

		$audioQueue?.destroy();

		const audioElement = document.getElementById('audioElement') as HTMLAudioElement | null;
		if (!audioElement) throw new Error('Audio element was not initialized.');
		const audioQueueInstance = new AudioQueue(audioElement);
		audioQueue.set(audioQueueInstance);

		// Reset direct terminal enabled states — selectedTerminalId starts null on every page load
		if ($settings?.terminalServers?.some((s) => s.enabled)) {
			settings.set({
				...$settings,
				terminalServers: ($settings.terminalServers ?? []).map((s) => ({ ...s, enabled: false }))
			});
		}

		const showControlsSubscribe = showControls.subscribe(async (value) => {
			await tick();
			if (controlPane && !$mobile) {
				try {
					if (value) {
						controlPaneComponent?.openPane();
					} else {
						controlPane.collapse();
					}
				} catch (e) {
					// ignore
				}
			}

			if (!value) {
				showCallOverlay.set(false);
				showArtifacts.set(false);
				showEmbeds.set(false);
			}
		});

		const selectedFolderSubscribe = selectedFolder.subscribe(async (folder) => {
			await tick();
			if (
				folder?.data?.model_ids &&
				JSON.stringify(selectedModels) !== JSON.stringify(folder.data.model_ids)
			) {
				selectedModels = folder.data.model_ids;

				console.log('Set selectedModels from folder data:', selectedModels);
			}
		});

		const storageChatInput = sessionStorage.getItem(
			`chat-input${chatIdProp ? `-${chatIdProp}` : ''}`
		);

		const init = async () => {
			if (!chatIdProp) {
				loading = false;
				loadedChatViewportReady = true;
				await tick();
				if (!newChatSelectionReady && $page.url.pathname === '/') await restoreNewChatModels();
			}

			if (storageChatInput) {
				prompt = '';
				messageInput?.setText('');

				files = [];
				selectedToolIds = [];
				webSearchEnabled = false;
				deepSearchEnabled = false;
				learningEnabled = false;
				fileGenerationEnabled = false;
				stableDiffusionEnabled = false;
				musicGenerationEnabled = false;
				videoGenerationEnabled = false;
				model3dEnabled = false;

				try {
					const input = JSON.parse(storageChatInput);

					if (!$temporaryChatEnabled) {
						messageInput?.setText(input.prompt);
						files = input.files;
						selectedToolIds = input.selectedToolIds;
						webSearchEnabled = input.webSearchEnabled;
						deepSearchEnabled = input.deepSearchEnabled ?? false;
						learningEnabled = input.learningEnabled ?? false;
						fileGenerationEnabled = input.fileGenerationEnabled === true;
						stableDiffusionEnabled = input.stableDiffusionEnabled ?? false;
						musicGenerationEnabled = input.musicGenerationEnabled ?? false;
						videoGenerationEnabled = input.videoGenerationEnabled ?? false;
						model3dEnabled = input.model3dEnabled ?? false;
						model3dQuality = normalizeModel3dQuality(input.model3dQuality);
						videoGenerationModel = normalizeVideoGenerationModel(localStorage.getItem('neveai.videoModel') ?? input.videoGenerationModel);
						normalizeExclusiveFeatureToggles();
						thinkingExtendedEnabled = input.thinkingExtendedEnabled ?? thinkingExtendedEnabled;
					}
				} catch (e) {}
			}

			const chatInput = document.getElementById('chat-input');
			chatInput?.focus();
		};
		init();

		return () => {
			try {
				showControlsSubscribe();
				selectedFolderSubscribe();
				window.removeEventListener('message', onMessageHandler);
				$socket?.off('events', chatEventHandler);
				audioQueueInstance?.destroy();
				audioQueue.set(null);
				loadedChatLayoutController?.abort();
				if (scrollRAF) {
					cancelAnimationFrame(scrollRAF);
					scrollRAF = null;
				}
				if (scrollStateRAF) {
					cancelAnimationFrame(scrollStateRAF);
					scrollStateRAF = null;
				}
				if (generationSpacerRAF) {
					cancelAnimationFrame(generationSpacerRAF);
					generationSpacerRAF = null;
				}
				cancelMessagesBottomWheelLock();
				cancelGenerationAnchorRAF();
				cancelBottomNavigation?.();
				if (codeBlockScrollTimer) {
					clearTimeout(codeBlockScrollTimer);
					codeBlockScrollTimer = null;
				}
				if (scrollToBottomButtonSuppressTimer) {
					clearTimeout(scrollToBottomButtonSuppressTimer);
					scrollToBottomButtonSuppressTimer = null;
				}
				stopChatRenderDebug?.();
				stopChatRenderDebug = null;
			} catch (e) {
				console.error(e);
			}
		};
	});

	// File upload functions

	const uploadWeb = async (urls) => {
		if ($user?.role !== 'admin' && !($user?.permissions?.chat?.web_upload ?? true)) {
			toast.error($i18n.t('You do not have permission to upload web content.'));
			return;
		}

		if (!Array.isArray(urls)) {
			urls = [urls];
		}

		// Create file items first
		const fileItems = urls.map((url) => ({
			type: 'text',
			name: url,
			collection_name: '',
			status: 'uploading',
			context: 'full',
			url,
			error: ''
		}));

		// Display all items at once
		files = [...files, ...fileItems];

		for (const fileItem of fileItems) {
			try {
				const res = isYoutubeUrl(fileItem.url)
					? await processYoutubeVideo(localStorage.token, fileItem.url)
					: await processWeb(localStorage.token, '', fileItem.url);

				if (res) {
					fileItem.status = 'uploaded';
					fileItem.collection_name = res.collection_name;
					fileItem.file = {
						...res.file,
						...fileItem.file
					};
				}

				files = [...files];
			} catch (e) {
				files = files.filter((f) => f.name !== fileItem.url);
				toast.error(`${e}`);
			}
		}
	};

	const onUpload = async (event) => {
		const { type, data } = event;

		if (type === 'web') {
			await uploadWeb(data);
		}
	};

	let contentsDebounceTimer = null;

	const onHistoryChange = (history, artifactsEnabled, selectedArtifact = null, panelActive = false) => {
		const current = history?.messages?.[history?.currentId];
		artifactGenerating.set(artifactsEnabled && panelActive && current?.role === 'assistant' && current.done === false);
		if (!artifactsEnabled) {
			clearTimeout(contentsDebounceTimer);
			contentsDebounceTimer = null;
			artifactContents.set([]);
			return;
		}
		if (!panelActive) {
			clearTimeout(contentsDebounceTimer);
			contentsDebounceTimer = null;
			return;
		}

		if (history) {
			if (contentsDebounceTimer) return;
			contentsDebounceTimer = setTimeout(() => {
				contentsDebounceTimer = null;
				getContents();
			}, 250);
		} else {
			clearTimeout(contentsDebounceTimer);
			artifactContents.set([]);
		}
	};

	$: onHistoryChange(history, $showArtifacts, $artifactSelection, $showControls && $artifactPanelActive);

	const getContents = () => {
		artifactContents.set(getConversationArtifacts(history, $artifactContents ?? [], $artifactSelection, $showControls && $artifactPanelActive));
	};

	//////////////////////////
	// Web functions
	//////////////////////////

	afterNavigate(async ({ to }) => {
		if (to?.url.pathname === '/') {
			await tick();
			initNewChat();
			banners.set(await getBanners(localStorage.token).catch(() => []));
		}
		stopAudio();
	});

	const restoreNewChatModels = async () => {
		waitingForModelList = !$models.length;
		if (waitingForModelList) {
			newChatSelectionReady = false;
			selectedModels = [''];
			return;
		}

		const availableModels = $models
			.filter((m) => !(m?.info?.meta?.hidden ?? false))
			.map((m) => m.id);

		const defaultModels = $config?.default_models ? $config?.default_models.split(',') : [];

		if ($page.url.searchParams.get('models') || $page.url.searchParams.get('model')) {
			const urlModels = (
				$page.url.searchParams.get('models') ||
				$page.url.searchParams.get('model') ||
				''
			)?.split(',');

			if (urlModels.length === 1) {
				if (!$models.find((m) => m.id === urlModels[0])) {
					// Model not found; open model selector and prefill
					const modelSelectorButton = document.getElementById('model-selector-0-button');
					if (modelSelectorButton) {
						modelSelectorButton.click();
						await tick();

						const modelSelectorInput = document.getElementById(
							'model-search-input'
						) as HTMLInputElement | null;
						if (modelSelectorInput) {
							modelSelectorInput.focus();
							modelSelectorInput.value = urlModels[0];
							modelSelectorInput.dispatchEvent(new Event('input'));
						}
					}
				} else {
					// Model found; set it as selected
					selectedModels = urlModels;
				}
			} else {
				// Multiple models; set as selected
				selectedModels = urlModels;
			}

			// Unavailable models filtering
			selectedModels = selectedModels.filter((modelId) =>
				$models.map((m) => m.id).includes(modelId)
			);
		} else {
			if ($selectedFolder?.data?.model_ids) {
				// Set from folder model IDs
				selectedModels = $selectedFolder?.data?.model_ids;
			} else {
				let sessionModels: unknown;
				try {
					sessionModels = JSON.parse(sessionStorage.getItem('selectedModels') ?? 'null');
				} catch { /* Fall back to the account preference. */ }
				sessionStorage.removeItem('selectedModels');
				const fromSession = Array.isArray(sessionModels)
					? sessionModels.filter((id) => availableModels.includes(id)) : [];
				selectedModels = fromSession.length ? fromSession : ($settings?.models ?? defaultModels);
			}

			// Unavailable & hidden models filtering
			selectedModels = selectedModels.filter((modelId) => availableModels.includes(modelId));
		}

		// Ensure at least one model is selected
		if (selectedModels.length === 0 || (selectedModels.length === 1 && selectedModels[0] === '')) {
			if (availableModels.length > 0) {
				if (defaultModels && defaultModels.length > 0) {
					selectedModels = defaultModels.filter((modelId) => availableModels.includes(modelId));
				}

				if (
					selectedModels.length === 0 ||
					(selectedModels.length === 1 && selectedModels[0] === '')
				) {
					// Only fall back to first available model if default models didn't resolve
					selectedModels = [availableModels?.at(0) ?? ''];
				}
			} else {
				selectedModels = [''];
			}
		}

		newChatSelectionReady = true;
	};

	const initNewChat = async () => {
		cancelBottomNavigation?.();
		console.log('initNewChat');
		if ($user?.role !== 'admin' && $user?.permissions?.chat?.temporary_enforced) {
			await temporaryChatEnabled.set(true);
		}

		if ($settings?.temporaryChatByDefault ?? false) {
			if ($temporaryChatEnabled === false) {
				await temporaryChatEnabled.set(true);
			} else if ($temporaryChatEnabled === null) {
				// if set to null set to false; refer to temp chat toggle click handler
				await temporaryChatEnabled.set(false);
			}
		}

		if ($user?.role !== 'admin' && !$user?.permissions?.chat?.temporary) {
			await temporaryChatEnabled.set(false);
		}
		await restoreNewChatModels();

		if ($mobile) {
			await showControls.set(false);
		}
		await showCallOverlay.set(false);
		await showArtifacts.set(false);

		if ($page.url.pathname.includes('/c/')) {
			window.history.replaceState(history.state, '', `/`);
		}

		autoScroll = true;
		anchoredGeneratingMessageId = null;
		visualMediaGenerationAnchorId = null;
		showScrollToBottomButton = false;
		generationBottomSpacerHeight = 0;
		generationSpacerScrollLimit = null;
		generationSpacerScrollAllowance = null;
		activeGenerationSpacerHeightLimit = null;
		lastMessagesScrollTop = 0;
		generationSpacerUpwardScrollIntentUntil = 0;

		resetInput();
		await chatId.set('');
		await chatTitle.set('');

		history = {
			messages: {},
			currentId: null
		};

		chatFiles = [];
		// params already cleared by resetInput() — do NOT overwrite here
		// (setDefaults() is async and would be clobbered)
		taskIds = null;
		messageQueue = [];

		if ($page.url.searchParams.get('youtube')) {
			await uploadWeb(`https://www.youtube.com/watch?v=${$page.url.searchParams.get('youtube')}`);
		}

		if ($page.url.searchParams.get('load-url')) {
			await uploadWeb($page.url.searchParams.get('load-url'));
		}

		if ($page.url.searchParams.get('web-search') === 'true') {
			setNativeIntegration('web_search');
		}

		if ($page.url.searchParams.get('tools')) {
			setNativeIntegration(null);
			selectedToolIds = $page.url.searchParams
				.get('tools')
				?.split(',')
				.map((id) => id.trim())
				.filter((id) => id);
		} else if ($page.url.searchParams.get('tool-ids')) {
			setNativeIntegration(null);
			selectedToolIds = $page.url.searchParams
				.get('tool-ids')
				?.split(',')
				.map((id) => id.trim())
				.filter((id) => id);
		}

		if ($page.url.searchParams.get('call') === 'true') {
			showCallOverlay.set(true);
			showControls.set(true);
		}

		if ($page.url.searchParams.get('q')) {
			const q = $page.url.searchParams.get('q') ?? '';
			messageInput?.setText(q);

			if (q) {
				if (($page.url.searchParams.get('submit') ?? 'true') === 'true') {
					await tick();
					submitPrompt(q);
				}
			}
		}

		const chatInput = document.getElementById('chat-input');
		setTimeout(() => chatInput?.focus(), 0);
	};

	const loadChat = async () => {
		cancelBottomNavigation?.();
		const requestedId = chatIdProp;
		chatId.set(requestedId);
		taskIds = null;

		if ($temporaryChatEnabled) {
			temporaryChatEnabled.set(false);
		}

		const loadedChat = await getChatById(localStorage.token, requestedId).catch(() => null);
		if ($chatId !== requestedId || chatIdProp !== requestedId) return false;
		chat = loadedChat;

		if (chat) {
			const loadedTags = await getTagsById(localStorage.token, requestedId).catch(() => []);
			if ($chatId !== requestedId || chatIdProp !== requestedId) return false;
			tags = loadedTags;

			const chatContent = chat.chat;

			if (chatContent) {
				console.log(chatContent);

				selectedModels =
					(chatContent?.models ?? undefined) !== undefined
						? chatContent.models
						: [chatContent.models ?? ''];

				if (!($user?.role === 'admin' || ($user?.permissions?.chat?.multiple_models ?? true))) {
					selectedModels = selectedModels.length > 0 ? [selectedModels[0]] : [''];
				}

				oldSelectedModelIds = structuredClone(selectedModels);

				history =
					(chatContent?.history ?? undefined) !== undefined
						? chatContent.history
						: convertMessagesToHistory(chatContent.messages);

				chatTitle.set(chatContent.title);

				params = chatContent?.params ?? {};
				chatFiles = chatContent?.files ?? [];

				autoScroll = true;
				anchoredGeneratingMessageId = null;
				visualMediaGenerationAnchorId = null;
				showScrollToBottomButton = false;
				generationBottomSpacerHeight = 0;
				generationSpacerScrollLimit = null;
				generationSpacerScrollAllowance = null;
				activeGenerationSpacerHeightLimit = null;
				lastMessagesScrollTop = 0;
				generationSpacerUpwardScrollIntentUntil = 0;

				// Update artifact contents synchronously before tick() so that Artifacts.svelte
				// mounts with the correct content (prevents stale preview from previous chat)
				getContents();

				await tick();

				const taskRes = await getTaskIdsByChatId(localStorage.token, requestedId).catch(() => null);
				if ($chatId !== requestedId || chatIdProp !== requestedId) return false;
				taskIds = taskRes?.task_ids?.length ? taskRes.task_ids : null;
				const current = history.messages[history.currentId];
				reopenedTurnId = taskIds && current?.role === 'assistant' && !current.done ? current.id : null;
				if (reopenedTurnId) autoScroll = false;
				for (const message of Object.values(history.messages) as any[]) {
					if (message?.role !== 'assistant') continue;
					// Keep unfinished replies in the active turn live; do not revive completed siblings.
					if (!taskIds || message.parentId !== current?.parentId) message.done = true;
				}
				history = history;

				await tick();

				return true;
			} else {
				return null;
			}
		}
	};

	const scrollToBottom = async (behavior: ScrollBehavior = 'auto') => {
		await tick();
		if (cancelBottomNavigation) return;
		if (messagesContainerElement) {
			messagesContainerElement.scrollTo({
				top: messagesContainerElement.scrollHeight,
				behavior
			});
		}
	};

	const waitForAnimationFrame = () =>
		new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));

	const waitForRenderedMedia = async (root: ParentNode, selector = 'img, video') => {
		const activatedImages = activateDeferredChatImages(root);
		const pendingMedia = Array.from(new Set<Element>([
			...root.querySelectorAll(selector), ...activatedImages
		])).map((element) => {
			if (element instanceof HTMLImageElement) {
				if (element.complete || element.loading === 'lazy') return Promise.resolve();
				return new Promise<void>((resolve) => {
					element.addEventListener('load', () => resolve(), { once: true });
					element.addEventListener('error', () => resolve(), { once: true });
				});
			}

			if (
				element instanceof HTMLVideoElement &&
				element.readyState < HTMLMediaElement.HAVE_METADATA
			) {
				return new Promise<void>((resolve) => {
					element.addEventListener('loadedmetadata', () => resolve(), { once: true });
					element.addEventListener('error', () => resolve(), { once: true });
				});
			}

			return Promise.resolve();
		});

		if (pendingMedia.length === 0) return;
		await Promise.all(pendingMedia);
	};

	const prepareLoadedChatBottom = async (expectedChatId: string) => {
		loadedChatLayoutController?.abort();
		const controller = new AbortController();
		loadedChatLayoutController = controller;
		try {
			await tick();
			if (controller.signal.aborted || $chatId !== expectedChatId || !messagesContainerElement) return false;
			// The composer mounted before the transcript; synchronize its reading gap while hidden.
			messagesContainerElement.closest('#chat-pane')?.querySelector('[data-composer-root]')
				?.dispatchEvent(new Event(SYNC_COMPOSER_LAYOUT));
			const ready = await prepareLoadedChatLayout(messagesContainerElement, controller.signal);
			if (!ready || $chatId !== expectedChatId) return false;
			updateScrollStateFromContainer({ updateAutoScroll: true });
			return true;
		} finally {
			if (loadedChatLayoutController === controller) loadedChatLayoutController = null;
		}
	};

	const isVisualMediaMessage = (message: any) =>
		Boolean(
			message?.statusHistory?.some((status: any) =>
				['stable_diffusion', 'video_generation'].includes(status?.action)
			)
		);

	const settleGeneratedVisualMedia = async (messageId: string) => {
		await tick();
		const messageElement = document.getElementById(`message-${messageId}`);
		if (!messageElement?.querySelector('[data-generated-visual-media]')) return;

		let timeoutId: ReturnType<typeof setTimeout> | null = null;
		await Promise.race([
			waitForRenderedMedia(
				messageElement,
				'[data-generated-visual-media] img, [data-generated-visual-media] video'
			),
			new Promise<void>((resolve) => {
				timeoutId = setTimeout(resolve, 5000);
			})
		]);
		if (timeoutId) clearTimeout(timeoutId);
		await waitForAnimationFrame();
		await waitForAnimationFrame();
	};


	const isMessagesContainerAtBottom = () => {
		if (!messagesContainerElement) return true;
		const effectiveScrollHeight = Math.max(
			messagesContainerElement.clientHeight,
			getMessagesContentHeight(messagesContainerElement, generationBottomSpacerHeight)
		);
		return (
			effectiveScrollHeight - messagesContainerElement.scrollTop <=
			messagesContainerElement.clientHeight + 5
		);
	};

	const updateScrollStateFromContainer = ({
		updateAutoScroll = !anchoredGeneratingMessageId
	}: { updateAutoScroll?: boolean } = {}) => {
		if (cancelBottomNavigation || (reopenedTurnId && reopenedTurnId === history.currentId && !history.messages[reopenedTurnId]?.done)) updateAutoScroll = false;
		if (!messagesContainerElement) {
			showScrollToBottomButton = false;
			return;
		}
		updateMessageScrollbar();

		const composer = messagesContainerElement.closest('#chat-pane')?.querySelector<HTMLElement>('#message-input-container');
		showScrollToBottomButton = hasHiddenMessageContentBelow(
			messagesContainerElement,
			composer?.getBoundingClientRect().top ?? messagesContainerElement.getBoundingClientRect().bottom
		) && Date.now() >= scrollToBottomButtonSuppressUntil;

		const activeMessageElement = anchoredGeneratingMessageId
			? document.getElementById(`message-${anchoredGeneratingMessageId}`)
			: null;

		if (activeMessageElement) {
			const hasHiddenContentBelow = !isMessagesContainerAtBottom();
			if (updateAutoScroll) {
				autoScroll = !hasHiddenContentBelow;
			}
			return;
		}

		const atBottom = isMessagesContainerAtBottom();
		if (updateAutoScroll) {
			autoScroll = atBottom;
		}
	};

	const scheduleScrollStateUpdate = ({
		updateAutoScroll = !anchoredGeneratingMessageId
	}: { updateAutoScroll?: boolean } = {}) => {
		if (scrollStateRAF) {
			cancelAnimationFrame(scrollStateRAF);
		}

		scrollStateRAF = requestAnimationFrame(() => {
			scrollStateRAF = null;
			updateScrollStateFromContainer({ updateAutoScroll });
		});
	};

	const preserveGenerationLimitOnContentShrink = (desiredTop: number, rememberHeight = false) => {
		if (!anchoredGeneratingMessageId || visualMediaGenerationAnchorId === anchoredGeneratingMessageId || textGenerationAnchorScrollTop === null || !messagesContainerElement) return;
		const message = document.getElementById(`message-${anchoredGeneratingMessageId}`);
		if (!message) return;
		const height = message.getBoundingClientRect().height;
		if (
			lastGenerationContentHeight !== null && height < lastGenerationContentHeight - 0.5 &&
			desiredTop > getMaxScrollWithoutGenerationSpacer() + 0.5
		) {
			// The reading position was preserved after a real reply reflow. Wheel
			// clamping must honor it too, not restore the earlier generation limit.
			textGenerationAnchorScrollTop = Math.max(textGenerationAnchorScrollTop, desiredTop);
		}
		if (rememberHeight) lastGenerationContentHeight = height;
	};

	const fitGenerationSpacerToViewport = async (
		desiredScrollTop = messagesContainerElement?.scrollTop ?? 0,
		preserveExistingPosition = false
	) => {
		if (!messagesContainerElement || (generationBottomSpacerHeight <= 0 && !preserveExistingPosition)) return;
		if (preserveExistingPosition) preserveGenerationLimitOnContentShrink(desiredScrollTop);

		const realScrollHeight = getMessagesContentHeight(messagesContainerElement, generationBottomSpacerHeight);
		const requestedSpacerHeight = Math.max(
			0,
			Math.ceil(desiredScrollTop + messagesContainerElement.clientHeight - realScrollHeight)
		);
		const nextSpacerHeight =
			preserveExistingPosition || activeGenerationSpacerHeightLimit === null
				? requestedSpacerHeight
				: Math.min(requestedSpacerHeight, activeGenerationSpacerHeightLimit);
		if (preserveExistingPosition && activeGenerationSpacerHeightLimit !== null) {
			activeGenerationSpacerHeightLimit = Math.max(activeGenerationSpacerHeightLimit, nextSpacerHeight);
		}

		const spacerHeightChanged =
			Math.abs(nextSpacerHeight - generationBottomSpacerHeight) > (preserveExistingPosition ? 0.5 : 1);
		if (spacerHeightChanged) {
			generationBottomSpacerHeight = nextSpacerHeight;
			await tick();
		}
		scheduleScrollStateUpdate({ updateAutoScroll: !anchoredGeneratingMessageId });
	};

	const scheduleGenerationSpacerFit = () => {
		if (
			!anchoredGeneratingMessageId ||
			!messagesContainerElement ||
			generationBottomSpacerHeight <= 0
		) {
			return;
		}

		if (generationSpacerRAF) {
			cancelAnimationFrame(generationSpacerRAF);
		}

		generationSpacerRAF = requestAnimationFrame(() => {
			generationSpacerRAF = null;
			fitGenerationSpacerToViewport();
		});
	};

	const waitForLayout = async (frames = 2) => {
		await tick();
		for (let i = 0; i < frames; i += 1) {
			await new Promise((resolve) => requestAnimationFrame(resolve));
		}
	};

	const positionMessageAtTop = (messageId: string, behavior: ScrollBehavior = 'auto', topOffset?: number) => {
		const messageElement = document.getElementById(`message-${messageId}`);
		if (!messageElement) return;

		if (!messagesContainerElement) {
			return;
		}

		const containerRect = messagesContainerElement.getBoundingClientRect();
		const messageRect = getMessageScrollAnchor(messageElement).getBoundingClientRect();
		const scrollMarginTop =
			topOffset ?? (parseFloat(getComputedStyle(messageElement).scrollMarginTop || '0') || 0);
		const nextTop = getMessageAnchorScrollTop(
			messagesContainerElement.scrollTop,
			containerRect.top,
			messageRect.top,
			scrollMarginTop
		);

		if (Math.abs(messagesContainerElement.scrollTop - nextTop) > 1) {
			messagesContainerElement.scrollTo({
				top: nextTop,
				behavior
			});
		}
	};

	const scrollToMessageTop = async (
		messageId: string,
		behavior: ScrollBehavior = 'auto',
		{ topOffset, layoutFrames = 2 }: { topOffset?: number; layoutFrames?: number } = {}
	) => {
		if (!messageId) return;
		if (layoutFrames > 0) {
			await waitForLayout(layoutFrames);
		} else {
			await tick();
		}

		positionMessageAtTop(messageId, behavior, topOffset);
	};

	const prepareGenerationSpacerForMessageTop = (
		messageId: string,
		topOffset = 0,
		includeReadingPadding = true
	) => {
		if (!messagesContainerElement || !messageId) return;

		const messageElement = document.getElementById(`message-${messageId}`);
		if (!messageElement) return;

		const containerRect = messagesContainerElement.getBoundingClientRect();
		const messageRect = getMessageScrollAnchor(messageElement).getBoundingClientRect();
		const targetTop =
			messagesContainerElement.scrollTop + messageRect.top - containerRect.top - topOffset;
		const naturalOverflow =
			getMessagesContentHeight(messagesContainerElement, generationBottomSpacerHeight) -
			messagesContainerElement.clientHeight;
		const requiredSpacerHeight = Math.max(
			0,
			Math.ceil(
				targetTop - naturalOverflow + (includeReadingPadding ? getGenerationBottomReadingPadding() : 0)
			)
		);

		if (Math.abs(requiredSpacerHeight - generationBottomSpacerHeight) > 1) {
			generationBottomSpacerHeight = requiredSpacerHeight;
			flushSync();
		}
	};

	const cancelGenerationAnchorRAF = () => {
		for (const frame of generationAnchorRAF) {
			cancelAnimationFrame(frame);
		}
		generationAnchorRAF = [];
	};

	const primeGeneratingMessageAnchor = (trackedMessageId?: string | null) => {
		if (!trackedMessageId) return;
		lastGenerationContentHeight = null;

		anchoredGeneratingMessageId = trackedMessageId;
		visualMediaGenerationAnchorId = null;
		generationSpacerScrollLimit = null;
		generationSpacerScrollAllowance = null;
		activeGenerationSpacerHeightLimit = null;
		generationSpacerUpwardScrollIntentUntil = 0;
		textGenerationAnchorScrollTop = null;
		textGenerationAnchorUserMoved = false;
		autoScroll = false;
		cancelGenerationAnchorRAF();

		if (generationSpacerRAF) {
			cancelAnimationFrame(generationSpacerRAF);
			generationSpacerRAF = null;
		}
	};

	const stabilizeGeneratingAnchor = (
		scrollTargetMessageId: string,
		trackedMessageId: string,
		topOffset = 0
	) => {
		cancelGenerationAnchorRAF();

		let attempts = 0;
		const run = () => {
			if (anchoredGeneratingMessageId !== trackedMessageId || attempts >= 5) {
				generationAnchorRAF = [];
				return;
			}

			attempts += 1;
			scrollToMessageTop(scrollTargetMessageId, 'auto', { topOffset, layoutFrames: 0 }).then(() => {
				const frame = requestAnimationFrame(run);
				generationAnchorRAF = [frame];
			});
		};

		const frame = requestAnimationFrame(run);
		generationAnchorRAF = [frame];
	};

	const anchorGeneratingMessageTop = async (
		scrollTargetMessageId: string,
		trackedMessageId = scrollTargetMessageId,
		{
			topOffset = 0,
			stabilizeAcrossFrames = true,
			includeReadingPadding = true
		}: {
			topOffset?: number;
			stabilizeAcrossFrames?: boolean;
			includeReadingPadding?: boolean;
		} = {}
	) => {
		lastGenerationContentHeight = null;
		anchoredGeneratingMessageId = trackedMessageId;
		if (visualMediaGenerationAnchorId !== trackedMessageId) {
			visualMediaGenerationAnchorId = null;
		}
		generationSpacerScrollLimit = null;
		generationSpacerScrollAllowance = null;
		autoScroll = false;
		flushSync();
		if (document.getElementById(`message-${scrollTargetMessageId}`)?.querySelector('[data-user-message-scroll-anchor]')) {
			// The attachment preview has just left the composer; reserve its final height before anchoring.
			const pane = messagesContainerElement?.closest<HTMLElement>('#chat-pane');
			const composer = pane?.querySelector<HTMLElement>('[data-composer-root]');
			if (composer?.dataset.ongoing === 'true') {
				composer.dispatchEvent(new Event(SYNC_COMPOSER_LAYOUT));
			}
		}
		prepareGenerationSpacerForMessageTop(scrollTargetMessageId, topOffset, includeReadingPadding);
		positionMessageAtTop(scrollTargetMessageId, 'auto', topOffset);
		await fitGenerationSpacerToViewport(messagesContainerElement?.scrollTop ?? 0);
		activeGenerationSpacerHeightLimit = generationBottomSpacerHeight;
		lastMessagesScrollTop = messagesContainerElement?.scrollTop ?? 0;
		textGenerationAnchorScrollTop = messagesContainerElement?.scrollTop ?? null;
		lastGenerationContentHeight = document.getElementById(`message-${trackedMessageId}`)?.getBoundingClientRect().height ?? null;
		textGenerationAnchorUserMoved = false;
		generationSpacerUpwardScrollIntentUntil = 0;
		autoScroll = false;
		if (stabilizeAcrossFrames) {
			stabilizeGeneratingAnchor(scrollTargetMessageId, trackedMessageId, topOffset);
		}
		scheduleScrollStateUpdate({ updateAutoScroll: false });
	};

	const anchorContinuingMessage = (messageId: string) => {
		primeGeneratingMessageAnchor(messageId);
		lastGenerationContentHeight = document.getElementById(`message-${messageId}`)?.getBoundingClientRect().height ?? null;
		activeGenerationSpacerHeightLimit = generationBottomSpacerHeight;
		lastMessagesScrollTop = messagesContainerElement?.scrollTop ?? 0;
		textGenerationAnchorScrollTop = messagesContainerElement?.scrollTop ?? null;
		textGenerationAnchorUserMoved = false;
		generationSpacerUpwardScrollIntentUntil = 0;
		autoScroll = false;
		scheduleScrollStateUpdate({ updateAutoScroll: false });
	};

	const anchorVisualMediaGeneration = async (
		scrollTargetMessageId: string,
		trackedMessageId: string
	) => {
		primeGeneratingMessageAnchor(trackedMessageId);
		visualMediaGenerationAnchorId = trackedMessageId;
		await anchorGeneratingMessageTop(scrollTargetMessageId, trackedMessageId, {
			topOffset: USER_MESSAGE_ANCHOR_TOP_OFFSET_PX,
			stabilizeAcrossFrames: false,
			includeReadingPadding: false
		});
	};

	const anchorMusicGeneration = async (
		scrollTargetMessageId: string,
		trackedMessageId: string
	) => {
		primeGeneratingMessageAnchor(trackedMessageId);
		await anchorGeneratingMessageTop(scrollTargetMessageId, trackedMessageId, {
			topOffset: USER_MESSAGE_ANCHOR_TOP_OFFSET_PX,
			stabilizeAcrossFrames: true
		});
	};

	const getMaxScrollWithoutGenerationSpacer = () => {
		if (!messagesContainerElement) return 0;
		return Math.max(
			0,
			getMessagesContentHeight(messagesContainerElement, generationBottomSpacerHeight) -
				messagesContainerElement.clientHeight
		);
	};

	const setGenerationSpacerScrollLimit = (scrollTop: number) => {
		generationSpacerScrollLimit = scrollTop;
		generationSpacerScrollAllowance = Math.max(
			0,
			scrollTop - getMaxScrollWithoutGenerationSpacer()
		);
	};

	const getIdleGenerationSpacerScrollLimit = () => {
		if (
			!messagesContainerElement ||
			generationBottomSpacerHeight <= 0 ||
			generationSpacerScrollLimit === null
		) {
			return null;
		}

		const spacerAllowance =
			generationSpacerScrollAllowance ??
			Math.max(0, generationSpacerScrollLimit - getMaxScrollWithoutGenerationSpacer());

		return Math.min(
			getMessagesMaxScrollTop(),
			getMaxScrollWithoutGenerationSpacer() + spacerAllowance
		);
	};

	const releaseGeneratingMessageAnchor = (messageId?: string) => {
		if (!messageId || anchoredGeneratingMessageId === messageId) {
			lastGenerationContentHeight = null;
			if (
				messagesContainerElement &&
				generationBottomSpacerHeight > 0 &&
				generationSpacerScrollLimit === null
			) {
				setGenerationSpacerScrollLimit(messagesContainerElement.scrollTop);
			}
			anchoredGeneratingMessageId = null;
			if (!messageId || visualMediaGenerationAnchorId === messageId) {
				visualMediaGenerationAnchorId = null;
			}
			textGenerationAnchorScrollTop = null;
			textGenerationAnchorUserMoved = false;
			activeGenerationSpacerHeightLimit = null;
			generationSpacerUpwardScrollIntentUntil = 0;
			cancelGenerationAnchorRAF();
			if (generationSpacerRAF) {
				cancelAnimationFrame(generationSpacerRAF);
				generationSpacerRAF = null;
			}
		}
	};

	const clearGenerationSpacerIfSafe = async () => {
		if (!messagesContainerElement || generationBottomSpacerHeight <= 0) return;

		await tick();
		const maxScrollWithoutSpacer = Math.max(
			0,
			getMessagesContentHeight(messagesContainerElement, generationBottomSpacerHeight) -
				messagesContainerElement.clientHeight
		);

		if (messagesContainerElement.scrollTop <= maxScrollWithoutSpacer + 0.5) {
			generationBottomSpacerHeight = 0;
			generationSpacerScrollLimit = null;
			generationSpacerScrollAllowance = null;
			await tick();
			updateScrollStateFromContainer({ updateAutoScroll: true });
		} else {
			setGenerationSpacerScrollLimit(messagesContainerElement.scrollTop);
		}
	};

	const clampIdleGenerationSpacerScroll = () => {
		if (
			!messagesContainerElement ||
			anchoredGeneratingMessageId ||
			generating ||
			generationBottomSpacerHeight <= 0 ||
			generationSpacerScrollLimit === null
		) {
			return false;
		}

		const currentScrollLimit = getIdleGenerationSpacerScrollLimit();
		if (
			currentScrollLimit !== null &&
			messagesContainerElement.scrollTop > currentScrollLimit + 1
		) {
			messagesContainerElement.scrollTop = currentScrollLimit;
			return true;
		}

		return false;
	};

	const getMessagesMaxScrollTop = () => {
		if (!messagesContainerElement) return 0;
		return Math.max(
			0,
			messagesContainerElement.scrollHeight - messagesContainerElement.clientHeight
		);
	};

	const consumeGenerationSpacerDistance = (upwardDistance: number, currentScrollTop: number) => {
		const nextSpacerHeight = consumeGenerationSpacerHeight(generationBottomSpacerHeight, upwardDistance);
		if (generationBottomSpacerHeight - nextSpacerHeight < 0.5) return;
		const naturalMax = getMaxScrollWithoutGenerationSpacer();
		generationBottomSpacerHeight = nextSpacerHeight;
		if (anchoredGeneratingMessageId) activeGenerationSpacerHeightLimit = nextSpacerHeight;
		if (nextSpacerHeight === 0) {
			generationSpacerScrollLimit = null;
			generationSpacerScrollAllowance = null;
		} else if (!anchoredGeneratingMessageId && generationSpacerScrollLimit !== null) {
			generationSpacerScrollAllowance = Math.min(nextSpacerHeight, Math.max(0, currentScrollTop - naturalMax));
			generationSpacerScrollLimit = naturalMax + generationSpacerScrollAllowance;
		}
	};

	const consumeGenerationSpacerFromUpwardScroll = () => {
		if (!messagesContainerElement) return;

		const currentScrollTop = messagesContainerElement.scrollTop;
		const maxScrollTop = getMessagesMaxScrollTop();
		if (
			anchoredGeneratingMessageId &&
			visualMediaGenerationAnchorId !== anchoredGeneratingMessageId &&
			!cancelBottomNavigation &&
			currentScrollTop < lastMessagesScrollTop - 0.5 &&
			maxScrollTop < lastMessagesScrollTop - 0.5 &&
			Math.abs(currentScrollTop - maxScrollTop) <= 1
		) {
			// A collapsing tool result clamps to the new bottom; it is not an upward user scroll.
			void fitGenerationSpacerToViewport(lastMessagesScrollTop, true);
			flushSync();
			messagesContainerElement.scrollTop = lastMessagesScrollTop;
			return;
		}
		const upwardDistance = lastMessagesScrollTop - currentScrollTop;
		lastMessagesScrollTop = currentScrollTop;
		if (
			generationBottomSpacerHeight <= 0 ||
			upwardDistance <= 0 ||
			performance.now() > generationSpacerUpwardScrollIntentUntil
		) {
			return;
		}

		consumeGenerationSpacerDistance(upwardDistance, currentScrollTop);
	};

	const beginGenerationSpacerPointerScroll = () => {
		cancelBottomNavigation?.();
		if (!messagesContainerElement) return;
		if (anchoredGeneratingMessageId) {
			textGenerationAnchorUserMoved = true;
		}
		cancelGenerationAnchorRAF();
		lastMessagesScrollTop = messagesContainerElement.scrollTop;
		if (generationBottomSpacerHeight > 0) {
			generationSpacerUpwardScrollIntentUntil = Number.POSITIVE_INFINITY;
		}
	};

	const endGenerationSpacerPointerScroll = () => {
		if (generationSpacerUpwardScrollIntentUntil === Number.POSITIVE_INFINITY) {
			generationSpacerUpwardScrollIntentUntil = 0;
		}
	};

	const cancelMessagesBottomWheelLock = () => {
		messagesBottomWheelLockUntil = 0;
		if (messagesBottomWheelLockRAF) {
			cancelAnimationFrame(messagesBottomWheelLockRAF);
			messagesBottomWheelLockRAF = null;
		}
	};

	const clampMessagesBottomWheelJitter = () => {
		if (!messagesContainerElement || Date.now() > messagesBottomWheelLockUntil) {
			return false;
		}

		const maxScrollTop = getMessagesMaxScrollTop();
		const bottomGap = maxScrollTop - messagesContainerElement.scrollTop;

		if (bottomGap >= -2 && bottomGap <= 8) {
			if (Math.abs(messagesContainerElement.scrollTop - maxScrollTop) > 0.1) {
				messagesContainerElement.scrollTop = maxScrollTop;
			}
			showScrollToBottomButton = false;
			autoScroll = true;
			return true;
		}

		return false;
	};

	const scheduleMessagesBottomWheelLockClamp = () => {
		if (messagesBottomWheelLockRAF) return;

		const run = () => {
			messagesBottomWheelLockRAF = null;
			if (Date.now() > messagesBottomWheelLockUntil) {
				return;
			}

			clampMessagesBottomWheelJitter();
			messagesBottomWheelLockRAF = requestAnimationFrame(run);
		};

		messagesBottomWheelLockRAF = requestAnimationFrame(run);
	};

	const preventMessagesBottomWheelJitter = (event: WheelEvent) => {
		// Let nested scrollable blocks handle their own wheel events; the viewport is locked by CSS.
		if (messagesContainerElement?.hasAttribute(RESIDUAL_CHAT_SCROLL_ATTRIBUTE)) return;
		cancelBottomNavigation?.();
		if (!messagesContainerElement) return;
		if (event.defaultPrevented || event.ctrlKey) return;
		if (anchoredGeneratingMessageId && visualMediaGenerationAnchorId !== anchoredGeneratingMessageId) {
			// A code/reasoning block retains its own scrolling, including its boundary behavior.
			for (const target of event.composedPath()) {
				if (target === messagesContainerElement) break;
				if (target instanceof HTMLElement && target.scrollHeight > target.clientHeight + 1 &&
					/^(auto|scroll)$/.test(getComputedStyle(target).overflowY)) return;
			}
		}
		if (anchoredGeneratingMessageId) {
			textGenerationAnchorUserMoved = true;
			cancelGenerationAnchorRAF();
		}

		if (event.deltaY < 0) {
			// At the top, keep consuming short-chat filler gradually without moving the transcript.
			if (!anchoredGeneratingMessageId && !generating && generationBottomSpacerHeight > 0 && messagesContainerElement.scrollTop <= 0.5) {
				const distance = event.deltaMode === 1 ? -event.deltaY * 16 : event.deltaMode === 2 ? -event.deltaY * messagesContainerElement.clientHeight : -event.deltaY;
				consumeGenerationSpacerDistance(distance, 0);
				flushSync();
				lastMessagesScrollTop = messagesContainerElement.scrollTop;
				event.preventDefault();
			}
			if (generationBottomSpacerHeight > 0) {
				generationSpacerUpwardScrollIntentUntil = performance.now() + 180;
			}
			cancelMessagesBottomWheelLock();
			return;
		}

		if (event.deltaY <= 0) return;
		generationSpacerUpwardScrollIntentUntil = 0;

		const idleGenerationScrollLimit =
			!anchoredGeneratingMessageId &&
			!generating &&
			generationBottomSpacerHeight > 0 &&
			generationSpacerScrollLimit !== null
				? getIdleGenerationSpacerScrollLimit()
				: null;

		if (idleGenerationScrollLimit !== null) {
			cancelMessagesBottomWheelLock();
			const wheelDeltaPixels =
				event.deltaMode === 1
					? event.deltaY * 16
					: event.deltaMode === 2
						? event.deltaY * messagesContainerElement.clientHeight
						: event.deltaY;

			if (messagesContainerElement.scrollTop + wheelDeltaPixels > idleGenerationScrollLimit) {
				event.preventDefault();
				if (messagesContainerElement.scrollTop < idleGenerationScrollLimit) {
					messagesContainerElement.scrollTop = idleGenerationScrollLimit;
				}
				scheduleScrollStateUpdate({ updateAutoScroll: false });
			}
			return;
		}

		if (anchoredGeneratingMessageId) {
			cancelMessagesBottomWheelLock();
			if (visualMediaGenerationAnchorId !== anchoredGeneratingMessageId && textGenerationAnchorScrollTop !== null) {
				const limit = getActiveGenerationScrollLimit(
					textGenerationAnchorScrollTop, getMaxScrollWithoutGenerationSpacer(), getMessagesMaxScrollTop()
				);
				const distance = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? messagesContainerElement.clientHeight : 1);
				if (messagesContainerElement.scrollTop + distance > limit) {
					event.preventDefault();
					if (Math.abs(messagesContainerElement.scrollTop - limit) > 0.5) messagesContainerElement.scrollTop = limit;
					// Observers must see the same position, before the asynchronous scroll event.
					lastMessagesScrollTop = messagesContainerElement.scrollTop;
					scheduleScrollStateUpdate({ updateAutoScroll: false });
				}
				return;
			}
			// Spacer sizing rounds up to whole pixels; do not scroll into that rounding remainder.
			if (
				visualMediaGenerationAnchorId === anchoredGeneratingMessageId &&
				generationBottomSpacerHeight > 0 &&
				getMessagesMaxScrollTop() - messagesContainerElement.scrollTop <= 1
			) {
				event.preventDefault();
			}
			return;
		}

		const maxScrollTop = getMessagesMaxScrollTop();
		const bottomGap = maxScrollTop - messagesContainerElement.scrollTop;

		if (bottomGap <= 8) {
			event.preventDefault();
			messagesBottomWheelLockUntil = Date.now() + 320;
			clampMessagesBottomWheelJitter();
			scheduleMessagesBottomWheelLockClamp();
		}
	};

	let reasoningScrollbarSuppressed = false;
	let messageScrollbarHidden = true;
	const updateMessageScrollbar = () => {
		if (messagesContainerElement) messageScrollbarHidden = !hasScrollableChatContent(
			messagesContainerElement, getMaxScrollWithoutGenerationSpacer()
		);
	};
	let accordionNavigationActive = false;
	const observeMessagesContentSize = (node: HTMLElement) => {
		if (typeof ResizeObserver === 'undefined') {
			return {};
		}
		const viewport = node.closest<HTMLElement>('#messages-container');
		const synchronizeHistoryPosition = () => {
			if (!messagesContainerElement) return;
			lastMessagesScrollTop = messagesContainerElement.scrollTop;
			if (anchoredGeneratingMessageId && !textGenerationAnchorUserMoved) {
				textGenerationAnchorScrollTop = lastMessagesScrollTop;
			}
		};
		viewport?.addEventListener(HISTORY_LAYOUT_EVENT, synchronizeHistoryPosition);
		const restoreMediaHover = viewport ? dismissTooltipsOnMediaScroll(viewport, () =>
			Boolean(anchoredGeneratingMessageId && visualMediaGenerationAnchorId === anchoredGeneratingMessageId)
		) : () => {};

		let resizeFrame: ReturnType<typeof requestAnimationFrame> | null = null;
		let reasoningLayout: { scrollTop: number; reclaimSpacer: boolean } | null = null;
		let reasoningLayoutTimer: ReturnType<typeof setTimeout> | null = null;
		let accordionFrame: ReturnType<typeof requestAnimationFrame> | null = null;
		let accordionLayout: {
			startTop: number; startMax: number; targetTop: number | null;
			followBottom: boolean; revealLimit: number; started: number; duration: number;
			reservedSpacer: number;
		} | null = null;
		const expandedPositions = new WeakMap<Element, { top: number; spacer: number }>();
		const applyAccordionLayout = () => {
			if (!accordionLayout || !messagesContainerElement) return false;
			if (generating || anchoredGeneratingMessageId) return false;
			const layout = accordionLayout;
			const naturalMax = layout.reservedSpacer > 0
				? getMessagesContentHeight(messagesContainerElement, generationBottomSpacerHeight) - messagesContainerElement.clientHeight
				: getMaxScrollWithoutGenerationSpacer();
			const progress = Math.min(1, (performance.now() - layout.started) / layout.duration);
			const { top, spacer } = getAccordionScrollPosition(layout, naturalMax, progress);
			if (generationBottomSpacerHeight !== spacer) {
				generationBottomSpacerHeight = spacer;
				flushSync();
			}
			messagesContainerElement.scrollTop = top;
			lastMessagesScrollTop = messagesContainerElement.scrollTop;
			updateScrollStateFromContainer({ updateAutoScroll: false });
			return true;
		};
		const applyReasoningLayout = () => {
			if (applyAccordionLayout()) return true;
			if (!reasoningLayout || !messagesContainerElement) return false;
			if (
				getMessagesMaxScrollTop() < reasoningLayout.scrollTop ||
				(reasoningLayout.reclaimSpacer && generationBottomSpacerHeight > 0)
			) {
				void fitGenerationSpacerToViewport(reasoningLayout.scrollTop, true);
				flushSync();
			}
			messagesContainerElement.scrollTop = reasoningLayout.scrollTop;
			lastMessagesScrollTop = messagesContainerElement.scrollTop;
			if (anchoredGeneratingMessageId) textGenerationAnchorScrollTop = lastMessagesScrollTop;
			updateScrollStateFromContainer({ updateAutoScroll: false });
			return true;
		};
		const handleReasoningLayout = (event: Event) => {
			if (!messagesContainerElement) return;
			const detail = (event as CustomEvent).detail;
			if (!generating && !anchoredGeneratingMessageId && !detail?.automatic) {
				cancelReasoningLayout();
				const element = event.target as Element;
				const top = messagesContainerElement.scrollTop;
				const naturalMax = getMaxScrollWithoutGenerationSpacer();
				const followBottom = getMessagesMaxScrollTop() - top <= 24;
				const opening = detail?.opening !== false;
				const previous = opening ? null : expandedPositions.get(element) ?? null;
				const reservedSpacer = previous?.spacer ?? (
					top > Math.ceil(naturalMax) + 1 ? generationBottomSpacerHeight : 0
				);
				const previousTop = previous?.top ?? null;
				if (opening && (followBottom || reservedSpacer > 0)) expandedPositions.set(element, { top, spacer: reservedSpacer });
				else expandedPositions.delete(element);
				accordionLayout = {
					startTop: top, startMax: reservedSpacer > 0
						? getMessagesContentHeight(messagesContainerElement, generationBottomSpacerHeight) - messagesContainerElement.clientHeight
						: naturalMax,
					reservedSpacer,
					targetTop: previousTop !== null && top >= previousTop - 24 ? previousTop : null,
					followBottom: opening && followBottom,
					revealLimit: Math.max(0, element.getBoundingClientRect().top - messagesContainerElement.getBoundingClientRect().top - 24),
					started: performance.now(), duration: Math.max(220, Number(detail?.duration || 0) + 50)
				};
				accordionNavigationActive = true;
				reasoningScrollbarSuppressed = getMessagesMaxScrollTop() <= 1;
				generationSpacerScrollLimit = null;
				generationSpacerScrollAllowance = null;
				cancelMessagesBottomWheelLock();
				if (generationSpacerRAF) cancelAnimationFrame(generationSpacerRAF);
				generationSpacerRAF = null;
				const animate = () => {
					if (!accordionLayout) return;
					if (!applyAccordionLayout()) {
						accordionLayout = null;
						accordionFrame = null;
						accordionNavigationActive = false;
						reasoningScrollbarSuppressed = false;
						return;
					}
					if (performance.now() - accordionLayout.started >= accordionLayout.duration) {
						accordionLayout.started = performance.now() - accordionLayout.duration;
						applyAccordionLayout();
						accordionLayout = null;
						accordionFrame = null;
						accordionNavigationActive = false;
						reasoningScrollbarSuppressed = false;
						if (generationBottomSpacerHeight > 0) setGenerationSpacerScrollLimit(messagesContainerElement.scrollTop);
						updateScrollStateFromContainer();
					} else accordionFrame = requestAnimationFrame(animate);
				};
				accordionFrame = requestAnimationFrame(animate);
				return;
			}
			reasoningScrollbarSuppressed = getMessagesMaxScrollTop() <= 1;
			// Accordion changes preserve the reading position; they never navigate to the bottom.
			reasoningLayout = {
				scrollTop: messagesContainerElement.scrollTop,
				reclaimSpacer: !generating && !anchoredGeneratingMessageId
			};
			cancelMessagesBottomWheelLock();
			cancelGenerationAnchorRAF();
			if (generationSpacerRAF) {
				cancelAnimationFrame(generationSpacerRAF);
				generationSpacerRAF = null;
			}
			if (reasoningLayoutTimer) clearTimeout(reasoningLayoutTimer);
			reasoningLayoutTimer = setTimeout(() => {
				applyReasoningLayout();
				reasoningLayout = null;
				reasoningLayoutTimer = null;
				reasoningScrollbarSuppressed = false;
				updateScrollStateFromContainer();
			}, Math.max(220, Number((event as CustomEvent).detail?.duration || 0) + 50));
		};
		const cancelReasoningLayout = () => {
			if (accordionFrame) cancelAnimationFrame(accordionFrame);
			accordionFrame = null;
			if (accordionLayout) {
				const reserved = accordionLayout.reservedSpacer;
				accordionLayout = null;
				if (!reserved) generationBottomSpacerHeight = 0;
				generationSpacerScrollLimit = null;
				generationSpacerScrollAllowance = null;
				if (reserved && messagesContainerElement) setGenerationSpacerScrollLimit(messagesContainerElement.scrollTop);
			}
			accordionNavigationActive = false;
			reasoningLayout = null;
			reasoningScrollbarSuppressed = false;
			if (reasoningLayoutTimer) clearTimeout(reasoningLayoutTimer);
			reasoningLayoutTimer = null;
		};
		node.addEventListener('neve:reasoning-layout', handleReasoningLayout);
		node.addEventListener('neve:chat-layout', handleReasoningLayout);
		node.addEventListener('wheel', cancelReasoningLayout, { passive: true });
		node.addEventListener('pointerdown', cancelReasoningLayout);
		node.addEventListener('keydown', cancelReasoningLayout);
		const preserveGenerationPosition = () => {
			updateMessageScrollbar();
			if (applyReasoningLayout()) return;
			if (!anchoredGeneratingMessageId || visualMediaGenerationAnchorId === anchoredGeneratingMessageId || textGenerationAnchorScrollTop === null || !messagesContainerElement || cancelBottomNavigation) return;
			const desiredTop = textGenerationAnchorUserMoved ? lastMessagesScrollTop : textGenerationAnchorScrollTop;
			preserveGenerationLimitOnContentShrink(desiredTop, true);
			if (Math.abs(messagesContainerElement.scrollTop - desiredTop) <= 0.5 && getMessagesMaxScrollTop() >= desiredTop) return;
			// Status replacements and streamed markdown can shrink content and clamp scrolling before paint.
			void fitGenerationSpacerToViewport(desiredTop, true);
			flushSync();
			messagesContainerElement.scrollTop = desiredTop;
		};
		const contentObserver = new MutationObserver(preserveGenerationPosition);
		contentObserver.observe(node, {
			childList: true,
			characterData: true,
			attributes: true,
			attributeFilter: ['style', 'open'],
			subtree: true
		});
		const updateScrollbarGutter = () => {
			if (!messagesContainerElement) return;
			const gutter = (messagesContainerElement.offsetWidth - messagesContainerElement.clientWidth) / 2;
			messagesContainerElement.closest<HTMLElement>('#chat-pane')?.style.setProperty(
				'--chat-scrollbar-gutter', `${Math.max(0, gutter)}px`
			);
		};
		updateScrollbarGutter();
		const observer = new ResizeObserver(() => {
			updateScrollbarGutter();
			preserveGenerationPosition();
			if (resizeFrame) {
				cancelAnimationFrame(resizeFrame);
			}

			resizeFrame = requestAnimationFrame(() => {
				resizeFrame = null;
				if (applyReasoningLayout()) return;
				scheduleGenerationSpacerFit();
				clampIdleGenerationSpacerScroll();
				if (
					anchoredGeneratingMessageId &&
					!textGenerationAnchorUserMoved &&
					textGenerationAnchorScrollTop !== null &&
					messagesContainerElement
				) {
					messagesContainerElement.scrollTop = textGenerationAnchorScrollTop;
					updateScrollStateFromContainer({ updateAutoScroll: false });
				} else {
					updateScrollStateFromContainer({ updateAutoScroll: false });
				}
			});
		});

		observer.observe(node);
		// The viewport-filling wrapper can stay the same size while an accordion shrinks.
		const messagesContent = node.querySelector<HTMLElement>('[data-messages-content]');
		if (messagesContent) observer.observe(messagesContent);

		return {
			destroy() {
				viewport?.removeEventListener(HISTORY_LAYOUT_EVENT, synchronizeHistoryPosition);
				restoreMediaHover();
				cancelReasoningLayout();
				node.removeEventListener('neve:reasoning-layout', handleReasoningLayout);
				node.removeEventListener('neve:chat-layout', handleReasoningLayout);
				node.removeEventListener('wheel', cancelReasoningLayout);
				node.removeEventListener('pointerdown', cancelReasoningLayout);
				node.removeEventListener('keydown', cancelReasoningLayout);
				if (reasoningLayoutTimer) clearTimeout(reasoningLayoutTimer);
				reasoningScrollbarSuppressed = false;
				observer.disconnect();
				contentObserver.disconnect();
				if (resizeFrame) {
					cancelAnimationFrame(resizeFrame);
				}
			}
		};
	};

	let scrollRAF = null;
	const scheduleScrollToBottom = () => {
		if (!scrollRAF) {
			scrollRAF = requestAnimationFrame(async () => {
				scrollRAF = null;
				await scrollToBottom();
			});
		}
	};

	const scrollToBottomFromInput = async () => {
		cancelBottomNavigation?.();
		const isAnchoredGeneration = Boolean(anchoredGeneratingMessageId);
		if (isAnchoredGeneration) {
			textGenerationAnchorUserMoved = true;
		}
		cancelGenerationAnchorRAF();
		cancelMessagesBottomWheelLock();
		generationBottomSpacerHeight = 0;
		generationSpacerScrollLimit = null;
		generationSpacerScrollAllowance = null;
		activeGenerationSpacerHeightLimit = isAnchoredGeneration ? 0 : null;

		scrollToBottomButtonSuppressUntil = Date.now() + 500;
		showScrollToBottomButton = false;
		if (scrollToBottomButtonSuppressTimer) {
			clearTimeout(scrollToBottomButtonSuppressTimer);
		}
		if (generationSpacerRAF) {
			cancelAnimationFrame(generationSpacerRAF);
			generationSpacerRAF = null;
		}

		autoScroll = false;
		await tick();
		if (messagesContainerElement) {
			const element = messagesContainerElement;
			const from = element.scrollTop;
			const started = performance.now();
			const duration = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 320;
			await new Promise<void>((resolve) => {
				const finish = () => {
					if (bottomNavigationFrame !== null) cancelAnimationFrame(bottomNavigationFrame);
					bottomNavigationFrame = null;
					cancelBottomNavigation = null;
					resolve();
				};
				cancelBottomNavigation = finish;
				const move = (now: number) => {
					const progress = duration ? Math.max(0, Math.min(1, (now - started) / duration)) : 1;
					const target = Math.max(0, element.scrollHeight - element.clientHeight);
					element.scrollTop = from + (target - from) * (1 - Math.pow(1 - progress, 3));
					if (progress < 1) bottomNavigationFrame = requestAnimationFrame(move);
					else finish();
				};
				bottomNavigationFrame = requestAnimationFrame(move);
			});
		}
		if (!anchoredGeneratingMessageId) {
			autoScroll = isMessagesContainerAtBottom();
		}

		scrollToBottomButtonSuppressTimer = setTimeout(
			() => {
				scrollToBottomButtonSuppressTimer = null;
				scrollToBottomButtonSuppressUntil = 0;
				updateScrollStateFromContainer({ updateAutoScroll: !anchoredGeneratingMessageId });
			},
			500
		);
	};
	const chatCompletedHandler = async (_chatId, modelId, responseMessageId, messages) => {
		const res = modelId === legacyLearningId || isStandaloneMediaId(modelId) ? null : await chatCompleted(localStorage.token, {
			model: modelId,
			messages: messages.map((m) => ({
				id: m.id,
				role: m.role,
				content: m.content,
				info: m.info ? m.info : undefined,
				timestamp: m.timestamp,
				...(m.usage ? { usage: m.usage } : {}),
				...(m.sources ? { sources: m.sources } : {})
			})),
			model_item: $models.find((m) => m.id === modelId),
			chat_id: _chatId,
			session_id: $socket?.id,
			id: responseMessageId
		}).catch((error) => {
			toast.error(error === 'Model not found' ? $i18n.t('Model not found') : `${error}`);
			messages.at(-1).error = { content: error };

			return null;
		});

		if ($chatId !== _chatId) return;
		if (res !== null && res.messages) {
			// Update chat history with the new messages
			for (const message of res.messages) {
				if (message?.id) {
					// Add null check for message and message.id
					history.messages[message.id] = {
						...history.messages[message.id],
						...(history.messages[message.id].content !== message.content
							? { originalContent: history.messages[message.id].content }
							: {}),
						...message
					};
				}
			}
		}

		await tick();

		if ($chatId == _chatId) {
			if (!$temporaryChatEnabled) {
				chat = await updateChatById(localStorage.token, _chatId, {
					models: selectedModels,
					messages: messages,
					history: history,
					params: params,
					files: chatFiles
				});

				currentChatPage.set(1);
				await chats.set(await getChatList(localStorage.token, $currentChatPage));
			}
		}

		if ($chatId !== _chatId) return;
		if (history.messages[history.currentId]?.done !== false) taskIds = null;

		if (!stableDiffusionEnabled && !musicGenerationEnabled && !videoGenerationEnabled && !model3dEnabled) {
			await restoreStableDiffusionStandbyModel();
		}

		// Process message queue - combine all queued messages and submit at once
		if (messageQueue.length > 0) {
			const queuedFeatures = messageQueue.at(0)?.features ?? null;
			const queuedImageModeDisplay = messageQueue.length === 1 ? messageQueue[0].imageModeDisplay : undefined;
			const combinedPrompt = messageQueue.map((m) => m.prompt).join('\n\n');
			const combinedFiles = messageQueue.flatMap((m) => m.files);
			messageQueue = [];

			// Set the files and submit
			files = combinedFiles;
			await tick();
			await submitPrompt(combinedPrompt, { features: queuedFeatures, imageModeDisplay: queuedImageModeDisplay });
		}
	};

	const chatActionHandler = async (_chatId, actionId, modelId, responseMessageId, event = null) => {
		const messages = createMessagesList(history, responseMessageId);

		const res = await chatAction(localStorage.token, actionId, {
			model: modelId,
			messages: messages.map((m) => ({
				id: m.id,
				role: m.role,
				content: m.content,
				info: m.info ? m.info : undefined,
				timestamp: m.timestamp,
				...(m.sources ? { sources: m.sources } : {})
			})),
			...(event ? { event: event } : {}),
			model_item: $models.find((m) => m.id === modelId),
			chat_id: _chatId,
			session_id: $socket?.id,
			id: responseMessageId
		}).catch((error) => {
			toast.error(`${error}`);
			messages.at(-1).error = { content: error };
			return null;
		});

		if (res !== null && res.messages) {
			// Update chat history with the new messages
			for (const message of res.messages) {
				history.messages[message.id] = {
					...history.messages[message.id],
					...(history.messages[message.id].content !== message.content
						? { originalContent: history.messages[message.id].content }
						: {}),
					...message
				};
			}
		}

		if ($chatId == _chatId) {
			if (!$temporaryChatEnabled) {
				chat = await updateChatById(localStorage.token, _chatId, {
					models: selectedModels,
					messages: messages,
					history: history,
					params: params,
					files: chatFiles
				});

				currentChatPage.set(1);
				await chats.set(await getChatList(localStorage.token, $currentChatPage));
			}
		}
	};

	const getChatEventEmitter = async (modelId: string, chatId: string = '') => {
		return setInterval(() => {
			$socket?.emit('usage', {
				action: 'chat',
				model: modelId,
				chat_id: chatId
			});
		}, 1000);
	};

	import { standaloneMedia, isStandaloneMediaId } from '$lib/utils/standaloneMedia';
	const createMessagePair = async (userPrompt) => {
		messageInput?.setText('');
		if (selectedModels.length === 0) {
			toast.error($i18n.t('Model not selected'));
		} else {
			const modelId = selectedModels[0];
			const model = $models.filter((m) => m.id === modelId).at(0);

			if (!model) {
				toast.error($i18n.t('Model not found'));
				return;
			}

			const messages = createMessagesList(history, history.currentId);
			const parentMessage = messages.length !== 0 ? messages.at(-1) : null;

			const userMessageId = uuidv4();
			const responseMessageId = uuidv4();

			const userMessage = {
				id: userMessageId,
				parentId: parentMessage ? parentMessage.id : null,
				childrenIds: [responseMessageId],
				role: 'user',
				content: userPrompt ? userPrompt : `[PROMPT] ${userMessageId}`,
				timestamp: Math.floor(Date.now() / 1000)
			};

			const responseMessage = {
				id: responseMessageId,
				parentId: userMessageId,
				childrenIds: [],
				role: 'assistant',
				content: `[RESPONSE] ${responseMessageId}`,
				done: true,

				model: modelId,
				modelName: model.name ?? model.id,
				modelIdx: 0,
				timestamp: Math.floor(Date.now() / 1000)
			};

			if (parentMessage) {
				parentMessage.childrenIds.push(userMessageId);
				history.messages[parentMessage.id] = parentMessage;
			}
			history.messages[userMessageId] = userMessage;
			history.messages[responseMessageId] = responseMessage;

			history.currentId = responseMessageId;

			await tick();

			if (autoScroll) {
				scrollToBottom();
			}

			if (messages.length === 0) {
				await initChatHandler(history);
			} else {
				await saveChatHandler($chatId, history);
			}
		}
	};

	const addMessages = async ({ modelId, parentId, messages }) => {
		const model = $models.filter((m) => m.id === modelId).at(0);

		let parentMessage = history.messages[parentId];
		let currentParentId = parentMessage ? parentMessage.id : null;
		for (const message of messages) {
			let messageId = uuidv4();

			if (message.role === 'user') {
				const userMessage = {
					id: messageId,
					parentId: currentParentId,
					childrenIds: [],
					timestamp: Math.floor(Date.now() / 1000),
					...message
				};

				if (parentMessage) {
					parentMessage.childrenIds.push(messageId);
					history.messages[parentMessage.id] = parentMessage;
				}

				history.messages[messageId] = userMessage;
				parentMessage = userMessage;
				currentParentId = messageId;
			} else {
				const responseMessage = {
					id: messageId,
					parentId: currentParentId,
					childrenIds: [],
					done: true,
					model: model.id,
					modelName: model.name ?? model.id,
					modelIdx: 0,
					timestamp: Math.floor(Date.now() / 1000),
					...message
				};

				if (parentMessage) {
					parentMessage.childrenIds.push(messageId);
					history.messages[parentMessage.id] = parentMessage;
				}

				history.messages[messageId] = responseMessage;
				parentMessage = responseMessage;
				currentParentId = messageId;
			}
		}

		history.currentId = currentParentId;
		await tick();

		if (autoScroll) {
			scrollToBottom();
		}

		if (messages.length === 0) {
			await initChatHandler(history);
		} else {
			await saveChatHandler($chatId, history);
		}
	};

	const chatCompletionEventHandler = async (data, message, eventChatId) => {
		const { id, done, choices, content, output, sources, selected_model_id, error, usage, finish_reason } = data;
		if (finish_reason != null) message.finish_reason = finish_reason;

		// Store raw OR-aligned output items from backend
		if (output) {
			message.output = output;
		}

		if (error) {
			await handleOpenAIError(error, message);
		}

		if (sources && !message?.sources) {
			message.sources = sources;
		}

		// Initialize buffer for this message if not already present
		if (!_contentBuffers.has(message.id)) {
			_contentBuffers.set(message.id, message.content ?? '');
		}

		if (choices) {
			if (choices[0]?.message?.content) {
				// Non-stream response — still buffer it
				_contentBuffers.set(
					message.id,
					(_contentBuffers.get(message.id) ?? '') + choices[0].message.content
				);
			} else {
				// Stream response — accumulate in plain JS buffer (no proxy mutation)
				let value = choices[0]?.delta?.content ?? '';
				let current = _contentBuffers.get(message.id) ?? '';
				if (!(current === '' && value === '\n')) {
					_contentBuffers.set(message.id, current + value);

					if (navigator.vibrate && ($settings?.hapticFeedback ?? false)) {
						navigator.vibrate(5);
					}

					// Emit chat event for TTS (only when call overlay is active)
					if ($showCallOverlay) {
						const buffered = _contentBuffers.get(message.id);
						const messageContentParts = getMessageContentParts(
							removeAllDetails(buffered),
							$config?.audio?.tts?.split_on ?? 'punctuation'
						);
						messageContentParts.pop();

						if (
							messageContentParts.length > 0 &&
							messageContentParts[messageContentParts.length - 1] !== message.lastSentence
						) {
							message.lastSentence = messageContentParts[messageContentParts.length - 1];
							eventTarget.dispatchEvent(
								new CustomEvent('chat', {
									detail: {
										id: message.id,
										content: messageContentParts[messageContentParts.length - 1]
									}
								})
							);
						}
					}
				}
			}
		}

		if (content) {
			_contentBuffers.set(message.id, content);

			if (navigator.vibrate && ($settings?.hapticFeedback ?? false)) {
				navigator.vibrate(5);
			}

			// Emit chat event for TTS (only when call overlay is active)
			if ($showCallOverlay) {
				const buffered = _contentBuffers.get(message.id);
				const messageContentParts = getMessageContentParts(
					removeAllDetails(buffered),
					$config?.audio?.tts?.split_on ?? 'punctuation'
				);
				messageContentParts.pop();

				if (
					messageContentParts.length > 0 &&
					messageContentParts[messageContentParts.length - 1] !== message.lastSentence
				) {
					message.lastSentence = messageContentParts[messageContentParts.length - 1];
					eventTarget.dispatchEvent(
						new CustomEvent('chat', {
							detail: {
								id: message.id,
								content: messageContentParts[messageContentParts.length - 1]
							}
						})
					);
				}
			}
		}

		if (selected_model_id) {
			message.selectedModelId = selected_model_id;
		}

		if (usage) {
			message.usage = usage;
			history.messages[message.id] = message;
		}

		if (done) {
			if (finish_reason === 'length' && eventChatId === $chatId) {
				toast.error($i18n.t('The response reached the token limit before finishing.'), {
					id: `generation-limit-${eventChatId}-${message.id}`
				});
			}
			// Flush final buffered content to the proxy
			const finalContent = _contentBuffers.get(message.id) ?? message.content;
			message.content = finalContent;
			stopContentFlush(message.id);

			// Clear artifact debounce — we'll call getContents() directly below
			clearTimeout(contentsDebounceTimer);
			contentsDebounceTimer = null;

			const wasAnchored = anchoredGeneratingMessageId === message.id;
			const isVisualMediaCompletion = isVisualMediaMessage(message);
			message.done = true;

			// Immediately remove this chat from activeChatIds so spinner stops
			activeChatIds.update((ids) => {
				ids.delete(eventChatId);
				return new Set(ids);
			});

			if ($settings.responseAutoCopy) {
				copyToClipboard(message.content);
			}

			if ($settings.responseAutoPlayback && !$showCallOverlay) {
				await tick();
				document.getElementById(`speak-button-${message.id}`)?.click();
			}

			// Emit chat event for TTS (only when call overlay is active)
			if ($showCallOverlay) {
				let lastMessageContentPart =
					getMessageContentParts(
						removeAllDetails(message.content),
						$config?.audio?.tts?.split_on ?? 'punctuation'
					)?.at(-1) ?? '';
				if (lastMessageContentPart) {
					eventTarget.dispatchEvent(
						new CustomEvent('chat', {
							detail: { id: message.id, content: lastMessageContentPart }
						})
					);
				}
			}
			eventTarget.dispatchEvent(
				new CustomEvent('chat:finish', {
					detail: {
						id: message.id,
						content: message.content
					}
				})
			);

			history.messages[message.id] = message;

			await tick();
			if (wasAnchored) {
				updateScrollStateFromContainer({ updateAutoScroll: false });
			} else if (autoScroll && !isVisualMediaCompletion && !isMessagesContainerAtBottom()) {
				scrollToBottom();
			}

			// Refresh an already-open preview; completion never opens the panel.
			if ($showArtifacts && $showControls && $artifactPanelActive) getContents();

			await chatCompletedHandler(
				eventChatId,
				message.model,
				message.id,
				createMessagesList(history, message.id)
			);

			if (wasAnchored) {
				if (isVisualMediaCompletion) {
					await settleGeneratedVisualMedia(message.id);
				}
				await clearGenerationSpacerIfSafe();
				releaseGeneratingMessageAnchor(message.id);
				updateScrollStateFromContainer({ updateAutoScroll: false });
			}
		} else {
			// Start periodic flush (200ms) — this is the ONLY place reactive updates
			// happen during streaming, replacing per-token proxy mutations
			startContentFlush();
		}
	};

	//////////////////////////
	// Chat functions
	//////////////////////////

	type LocalModelLoadPlan = {
		modelFilename: string;
		gpuLayers: number;
		contextSize: number;
		mmprojFilename: string;
		cacheType: string;
		speculativeDecoding: string;
		tokenPrediction: string;
		contextShift: string;
		prioritizeGpu: boolean;
	};

	const normalizeLocalCacheType = (cacheType?: string | null) => {
		return cacheType && cacheType !== 'default' ? cacheType : 'f16';
	};

	const normalizeLocalSpeculativeDecoding = (speculativeDecoding?: string | null) => {
		return speculativeDecoding && speculativeDecoding !== 'default' ? speculativeDecoding : 'off';
	};

	const normalizeLocalTokenPrediction = (tokenPrediction?: string | null) => {
		if (tokenPrediction === 'auto') return 'auto';
		return tokenPrediction === 'on' ||
			tokenPrediction === 'stable' ||
			tokenPrediction === 'aggressive'
			? 'on'
			: 'off';
	};

	const normalizeLocalContextShift = (contextShift?: string | null) => {
		return contextShift === 'on' ? 'on' : 'off';
	};

	const isLocalTokenPredictionEnabled = (tokenPrediction?: string | null) => {
		return normalizeLocalTokenPrediction(tokenPrediction) !== 'off';
	};

	const isLocalContextShiftEnabled = (contextShift?: string | null) => {
		return normalizeLocalContextShift(contextShift) !== 'off';
	};

	const resolveLocalModelLoadPlan = async (
		model: any,
		modelId: string,
		loadedModel: LocalModel | null
	): Promise<LocalModelLoadPlan | null> => {
		const llamacppInfo = model.llamacpp ?? {};
		const modelFilename = llamacppInfo.filename ?? modelId;
		const loadPreferences = getLocalModelLoadPreferences();

		let contextSize = loadPreferences.context === 'auto' ? 0 : loadPreferences.context;
		if (contextSize === 0 && !(await getLlamaCppStatus(localStorage.token)).automatic_context) {
			// Keep already-loaded sessions usable until the updated backend is restarted.
			if (loadedModel?.n_ctx) contextSize = loadedModel.n_ctx;
			else throw new Error('Reinicie a interface para ativar o contexto automático atualizado.');
		}

		const mmProjFiles = await getMmProjFiles(localStorage.token);
		const matchingMmproj = findMatchingMmproj(modelFilename, mmProjFiles);
		const mmprojFilename = loadPreferences.vision === 'yes' ? matchingMmproj ?? '' : '';

		const tokenPrediction = normalizeLocalTokenPrediction(loadPreferences.tokenPrediction);
		const contextShift = normalizeLocalContextShift(loadPreferences.contextShift);
		const speculativeDecoding =
			isLocalContextShiftEnabled(contextShift) || isLocalTokenPredictionEnabled(tokenPrediction)
				? 'off'
				: normalizeLocalSpeculativeDecoding(loadPreferences.speculative);

		return {
			modelFilename,
			gpuLayers: llamacppInfo.n_gpu_layers ?? -1,
			contextSize,
			mmprojFilename,
			cacheType: normalizeLocalCacheType(loadPreferences.cache),
			speculativeDecoding,
			tokenPrediction,
			contextShift,
			prioritizeGpu: loadPreferences.prioritizeGpu
		};
	};

	const loadedLocalModelMatchesPlan = (loadedModel: LocalModel, loadPlan: LocalModelLoadPlan) => {
		return (
			(loadPlan.contextSize === 0 ? loadedModel.context_auto === true : loadedModel.n_ctx === loadPlan.contextSize && loadedModel.context_auto !== true) &&
			(loadedModel.mmproj_filename ?? '') === loadPlan.mmprojFilename &&
			normalizeLocalCacheType(loadedModel.cache_type) === loadPlan.cacheType &&
			normalizeLocalSpeculativeDecoding(loadedModel.speculative_decoding) ===
				loadPlan.speculativeDecoding &&
			normalizeLocalTokenPrediction(loadedModel.token_prediction) === loadPlan.tokenPrediction &&
			normalizeLocalContextShift(loadedModel.context_shift) === loadPlan.contextShift &&
			(loadedModel.prioritize_gpu ?? false) === loadPlan.prioritizeGpu
		);
	};

	const resolveLocalModelSelection = (modelId: string) => {
		const selectedModel = $models.find((model) => model.id === modelId);
		const baseModelId = selectedModel?.info?.base_model_id;
		const localModelId =
			(selectedModel as any)?.owned_by === 'llamacpp'
				? modelId
				: typeof baseModelId === 'string' && baseModelId.startsWith('local/')
					? baseModelId
					: null;

		if (!localModelId) return null;
		return {
			modelId: localModelId,
			model: $models.find((model) => model.id === localModelId) ?? selectedModel
		};
	};

	const ensureLocalModelsReady = async (modelIds: string[], { textOnly = false } = {}) => {
		if (!textOnly && (stableDiffusionEnabled || videoGenerationEnabled || model3dEnabled)) {
			// Standby belongs to the submitted backend job, including retries.
			return true;
		}

		for (const selectedModelId of modelIds) {
			const localSelection = resolveLocalModelSelection(selectedModelId);
			if (!localSelection?.model) {
				continue;
			}
			const { model, modelId } = localSelection;

			try {
				const loadedModels = await getLoadedLocalModels(localStorage.token);
				const loadedModel = loadedModels.find((lm) => lm.id === modelId) ?? null;

				const mediaGenerationRequested = !textOnly && (
					stableDiffusionEnabled || musicGenerationEnabled || videoGenerationEnabled || model3dEnabled
				);
				if (mediaGenerationRequested) {
					stableDiffusionStandbyModel =
						loadedModel ?? loadedModels[0] ?? stableDiffusionStandbyModel;
				}

				const loadPlan = await resolveLocalModelLoadPlan(model, modelId, loadedModel);
				if (loadPlan === null) {
					return false;
				}

				const needsLoad =
					loadedModel === null || !loadedLocalModelMatchesPlan(loadedModel, loadPlan);
				if (!needsLoad) {
					continue;
				}

				modelLoading = true;
				try {
					toast.info($i18n.t('Loading model... Please wait.'));

					const doLoad = () =>
						loadLocalModel(
							localStorage.token,
							loadPlan.modelFilename,
							loadPlan.gpuLayers,
							loadPlan.contextSize,
							loadPlan.mmprojFilename,
							loadPlan.cacheType,
							loadPlan.speculativeDecoding,
							loadPlan.tokenPrediction,
							loadPlan.contextShift,
							model.name ?? model.id,
							loadPlan.prioritizeGpu
						);
					let loadedResult;
					try {
						loadedResult = await doLoad();
					} catch (firstErr) {
						const firstErrorMessage = normalizeLlamaCppErrorMessage(
							firstErr,
							'Falha ao carregar modelo'
						);
						if (firstErrorMessage.toLowerCase().includes('tokens')) {
							throw firstErr;
						}
						console.warn('First load attempt failed, retrying in 3s...', firstErr);
						await new Promise((resolve) => setTimeout(resolve, 3000));
						loadedResult = await doLoad();
					}
					if (mediaGenerationRequested && !stableDiffusionStandbyModel) {
						stableDiffusionStandbyModel = loadedResult as LocalModel;
					}
					toast.success($i18n.t('Model loaded successfully!'));
					models.set(await getModels(localStorage.token, null, false, true));
				} finally {
					modelLoading = false;
				}
			} catch (err: any) {
				console.error('LlamaCpp model check failed:', err);
				showLocalModelLoadError(err);
				return false;
			}
		}

		return true;
	};

	setContext('prepare-text-model', async (modelId: string) => {
		if (!(await ensureLocalModelsReady([modelId], { textOnly: true }))) return null;
		return { params: {
			...$settings?.params,
			...params,
			...(resolveLocalModelSelection(modelId) ? {
				reasoning_mode: thinkingEnabled ? 'reasoning' : 'quick',
				reasoning_extended: thinkingExtendedEnabled,
				reasoning_unlimited: thinkingUnlimitedEnabled
			} : {}),
			...(!thinkingEnabled && currentModelsExplicitlyToggleReasoning() ? { no_think: true } : {})
		} };
	});

	let submittingPrompt = false;
	const submitPrompt = async (
		userPrompt: string,
		options: { _raw?: boolean; features?: Record<string, any> | null; imageModeDisplay?: ImageModeDisplay } = {}
	) => {
		if (submittingPrompt) return;
		submittingPrompt = true;
		try {
			return await submitPromptInternal(userPrompt, options);
		} finally {
			submittingPrompt = false;
		}
	};

	const submitPromptInternal = async (
		userPrompt,
		{
			_raw = false,
			features = null,
			imageModeDisplay = undefined
		}: { _raw?: boolean; features?: Record<string, any> | null; imageModeDisplay?: ImageModeDisplay } = {}
	) => {
		console.log('submitPrompt', userPrompt, $chatId);
		normalizeExclusiveFeatureToggles();
		// Keep the user's selected integration stable across asynchronous model
		// checks and the route change performed when the first message is sent.
		const requestFeatures = normalizeLearningRequestFeatures(snapshotVideoRequestFeatures(features ?? getFeatures(), $mobile));
		if (requestFeatures.stable_diffusion && requestFeatures.stable_diffusion_quality === 'qwen_image_2s') {
			const mode = requestFeatures.stable_diffusion_mode_options?.mode ?? 'normal';
			const error = imageModeSubmissionError(requestFeatures.stable_diffusion_mode_options ?? {mode:'normal'}, files);
			if (error) { toast.error($i18n.t(error)); return; }
			if (imageModeIsSwap(mode)) { const slots = imageSwapSlots(files); files = [slots.base, ...slots.references]; }
			userPrompt = imageModePrompt(mode, userPrompt);
			if (imageModeDisplay?.mode !== mode || imageModeDisplay?.prompt !== userPrompt) imageModeDisplay = undefined;
		} else {
			imageModeDisplay = undefined;
		}
		if (requestFeatures.model3d_generation) {
			if (files.length !== 1 || !files.some((file) => file?.type === 'image' || file?.content_type?.startsWith('image/'))) {
				toast.error($i18n.t('Attach one image to create a 3D model.'));
				return;
			}
			if (!userPrompt.trim()) userPrompt = $i18n.t('Create 3D model');
		}
		const _selectedModels = selectedModels.map((modelId) =>
			$models.map((m) => m.id).includes(modelId) ? modelId : ''
		);

		if (JSON.stringify(selectedModels) !== JSON.stringify(_selectedModels)) {
			selectedModels = _selectedModels;
		}

		if (!userPrompt.trim() && !files.some((file) => file?.pastedText === true)) {
			toast.error(
				files.length > 0
					? 'Escreva uma mensagem para enviar o anexo.'
					: $i18n.t('Please enter a prompt')
			);
			return;
		}
		if ((!selectedModels.length || selectedModels.includes('')) && !standaloneMedia(requestFeatures)) {
			toast.error($i18n.t('Model not selected'));
			return;
		}

		// ── LlamaCpp model-loaded check ──────────────────────────────
		for (const selectedModelId of selectedModels) {
			// These pipelines do not use the selected chat LLM. Loading it here can
			// compete with a media job that still owns the GPU in another chat.
			if (requestFeatures.stable_diffusion || requestFeatures.video_generation || requestFeatures?.model3d_generation) break;
			const localSelection = resolveLocalModelSelection(selectedModelId);
			if (localSelection?.model) {
				const { model, modelId } = localSelection;
				try {
					const loadedModels = await getLoadedLocalModels(localStorage.token);
					const loadedModel = loadedModels.find((lm) => lm.id === modelId) ?? null;

					const mediaGenerationRequested = Boolean(
						requestFeatures.stable_diffusion ||
							requestFeatures.music_generation ||
							requestFeatures.video_generation
					);
					if (mediaGenerationRequested) {
						stableDiffusionStandbyModel =
							loadedModel ?? loadedModels[0] ?? stableDiffusionStandbyModel;
					}

					const loadPlan = await resolveLocalModelLoadPlan(model, modelId, loadedModel);
					if (loadPlan === null) {
						return;
					}

					const needsLoad =
						loadedModel === null || !loadedLocalModelMatchesPlan(loadedModel, loadPlan);
					if (needsLoad) {
						modelLoading = true;
						try {
							toast.info($i18n.t('Loading model... Please wait.'));

							const doLoad = () =>
								loadLocalModel(
									localStorage.token,
									loadPlan.modelFilename,
									loadPlan.gpuLayers,
									loadPlan.contextSize,
									loadPlan.mmprojFilename,
									loadPlan.cacheType,
									loadPlan.speculativeDecoding,
									loadPlan.tokenPrediction,
									loadPlan.contextShift,
									model.name ?? model.id,
									loadPlan.prioritizeGpu
								);
							let loadedResult;
							try {
								loadedResult = await doLoad();
							} catch (firstErr) {
								const firstErrorMessage = normalizeLlamaCppErrorMessage(
									firstErr,
									'Falha ao carregar modelo'
								);
								if (firstErrorMessage.includes('Predição de tokens')) {
									throw firstErr;
								}
								console.warn('First load attempt failed, retrying in 3s...', firstErr);
								await new Promise((resolve) => setTimeout(resolve, 3000));
								loadedResult = await doLoad();
							}
							if (mediaGenerationRequested && !stableDiffusionStandbyModel) {
								stableDiffusionStandbyModel = loadedResult as LocalModel;
							}
							toast.success($i18n.t('Model loaded successfully!'));
							models.set(await getModels(localStorage.token, null, false, true));
						} finally {
							modelLoading = false;
						}
					}
				} catch (err: any) {
					console.error('LlamaCpp model check failed:', err);
					showLocalModelLoadError(err);
					return;
				}
			}
		}
		// ─────────────────────────────────────────────────────────────

		if (
			files.length > 0 &&
			files.filter((file) => file.type !== 'image' && file.status === 'uploading').length > 0
		) {
			toast.error(
				$i18n.t(`Oops! There are files still uploading. Please wait for the upload to complete.`)
			);
			return;
		}

		if (
			($config?.file?.max_count ?? null) !== null &&
			files.length + chatFiles.length > $config?.file?.max_count
		) {
			toast.error(
				$i18n.t(`You can only chat with a maximum of {{maxCount}} file(s) at a time.`, {
					maxCount: $config?.file?.max_count
				})
			);
			return;
		}

		// Check if there are pending tasks (more reliable than lastMessage.done)
		if (taskIds !== null && taskIds.length > 0) {
			if ($settings?.enableMessageQueue ?? true) {
				// Queue the message
				const _files = structuredClone(files);
				messageQueue = [
					...messageQueue,
					{
						id: uuidv4(),
						prompt: userPrompt,
						files: _files,
						features: requestFeatures,
						...(imageModeDisplay ? { imageModeDisplay } : {})
					}
				];
				// Clear input
				messageInput?.setText('');
				prompt = '';
				files = [];
				return;
			} else {
				// Interrupt: stop current generation and proceed
				await stopResponse();
				await tick();
			}
		}

		if (history?.currentId) {
			const lastMessage = history.messages[history.currentId];

			if (lastMessage.error && !lastMessage.content) discardFailedContextTurn();
		}

		const requestChatId = $chatId;
		const _files = structuredClone(files);
		await prepareUserMessageImageLayout(_files);
		if ($chatId !== requestChatId) return;
		messageInput?.setText('');
		prompt = '';

		const messages = createMessagesList(history, history.currentId);

		chatFiles.push(
			..._files.filter(
				(item) =>
					['doc', 'text', 'note', 'chat', 'folder', 'collection'].includes(item.type) ||
					(item.type === 'file' && !(item?.content_type ?? '').startsWith('image/'))
			)
		);
		chatFiles = chatFiles.filter(
			// Remove duplicates
			(item, index, array) =>
				array.findIndex((i) => JSON.stringify(i) === JSON.stringify(item)) === index
		);

		files = [];
		messageInput?.setText('');

		// Create user message
		let userMessageId = uuidv4();
		let userMessage = {
			id: userMessageId,
			parentId: messages.length !== 0 ? messages.at(-1).id : null,
			childrenIds: [],
			role: 'user',
			content: userPrompt,
			...(requestFeatures.guided_learning ? { guided_learning: true } : {}),
			...(imageModeDisplay ? { image_mode_display: imageModeDisplay } : {}),
			...(standaloneMedia(requestFeatures) && !selectedModels.some(Boolean) ? {standalone_media_features:structuredClone(requestFeatures)} : {}),
			...(requestFeatures.video_generation ? { video_generation_features: structuredClone(requestFeatures) } : {}),
			files: _files.length > 0 ? _files : undefined,
			timestamp: Math.floor(Date.now() / 1000), // Unix epoch
			models: selectedModels
		};

		// Add message to history and Set currentId to messageId
		history.messages[userMessageId] = userMessage;
		history.currentId = userMessageId;

		// Append messageId to childrenIds of parent message
		if (messages.length !== 0) {
			history.messages[messages.at(-1).id].childrenIds.push(userMessageId);
		}

		// focus on chat input
		const chatInput = document.getElementById('chat-input');
		chatInput?.focus();

		saveSessionSelectedModels();

		await sendMessage(history, userMessageId, { newChat: true, features: requestFeatures });
	};

	const sendMessage = async (
		_history,
		parentId: string,
		{
			messages = null,
			modelId = null,
			modelIdx = null,
			newChat = false,
			features = null
		}: {
			messages?: any[] | null;
			modelId?: string | null;
			modelIdx?: number | null;
			newChat?: boolean;
			features?: Record<string, any> | null;
		} = {}
	) => {
		// Creating the first persisted chat can trigger a navigation/state restore
		// before the request is sent. Freeze the selected integration beforehand.
		normalizeExclusiveFeatureToggles();
		const savedLearning = _history.messages[parentId]?.guided_learning ? { guided_learning: true } : null;
		const requestFeatures = normalizeLearningRequestFeatures(snapshotVideoRequestFeatures(features ?? savedLearning ?? _history.messages[parentId]?.standalone_media_features ?? _history.messages[parentId]?.video_generation_features ?? getFeatures(), $mobile));
		let _chatId = JSON.parse(JSON.stringify($chatId));
		_history = structuredClone(_history);

		const responseMessageIds: Record<PropertyKey, string> = {};
		const responseMessageOrder: string[] = [];
		// If modelId is provided, use it, else use selected model
		let selectedModelIds = modelId
			? [modelId]
			: atSelectedModel !== undefined
				? [atSelectedModel.id]
				: selectedModels;
		const media = standaloneMedia(requestFeatures);
		if (media) {
			selectedModelIds = selectedModelIds.filter(Boolean);
			if (!selectedModelIds.length) selectedModelIds = [media.id];
		}
		const resolveTarget = (id:string) => media?.id===id ? media : $models.find(m=>m.id===id);
		if (requestFeatures.model3d_generation) selectedModelIds = selectedModelIds.slice(0, 1);

		// Composer submissions already checked their load profile before clearing the draft.
		// Edited/resubmitted branches bypass that path and must check it here too.
		if (!requestFeatures.stable_diffusion && !requestFeatures.video_generation && !requestFeatures.model3d_generation &&
			(!newChat || requestFeatures.music_generation) &&
			!(await ensureLocalModelsReady(selectedModelIds, { textOnly: true }))) {
			return;
		}

		// Create response messages for each selected model
		for (const [_modelIdx, modelId] of selectedModelIds.entries()) {
			const model = resolveTarget(modelId);

			if (model) {
				let responseMessageId = uuidv4();
				let responseMessage = {
					parentId: parentId,
					id: responseMessageId,
					childrenIds: [],
					role: 'assistant',
					content: '',
					...(requestFeatures.video_generation ? { video_generation_features: structuredClone(requestFeatures) } : {}),
					token_usage_eligible: !(requestFeatures.stable_diffusion || requestFeatures.video_generation || requestFeatures?.model3d_generation),
					done: false,
					model: model.id,
					modelName: model.name ?? model.id,
					modelIdx: modelIdx ? modelIdx : _modelIdx,
					timestamp: Math.floor(Date.now() / 1000) // Unix epoch
				};

				// Add message to history and Set currentId to messageId
				history.messages[responseMessageId] = responseMessage;
				history.currentId = responseMessageId;

				// Append messageId to childrenIds of parent message
				if (parentId !== null && history.messages[parentId]) {
					// Add null check before accessing childrenIds
					history.messages[parentId].childrenIds = [
						...history.messages[parentId].childrenIds,
						responseMessageId
					];
				}

				responseMessageIds[`${modelId}-${modelIdx ? modelIdx : _modelIdx}`] = responseMessageId;
				responseMessageOrder.push(responseMessageId);
			}
		}

		const initialResponseMessageId = responseMessageOrder[0] ?? null;
		history = history;

		if (initialResponseMessageId) {
			recordIntegrationUse($user?.id, requestFeatures);
			if (requestFeatures?.stable_diffusion || requestFeatures?.video_generation || requestFeatures?.model3d_generation) {
				await anchorVisualMediaGeneration(parentId, initialResponseMessageId);
			} else if (requestFeatures?.music_generation) {
				await anchorMusicGeneration(parentId, initialResponseMessageId);
			} else {
				primeGeneratingMessageAnchor(initialResponseMessageId);
				await anchorGeneratingMessageTop(parentId, initialResponseMessageId, {
					topOffset: USER_MESSAGE_ANCHOR_TOP_OFFSET_PX,
					stabilizeAcrossFrames: false
				});
			}
		}

		// Create new chat if newChat is true and first user message
		if (newChat && _history.messages[_history.currentId].parentId === null) {
			_chatId = await initChatHandler(_history);
		}

		_history = structuredClone(history);
		// Save chat after all messages have been created
		await saveChatHandler(_chatId, _history);

		await Promise.all(
			selectedModelIds.map(async (modelId, _modelIdx) => {
				console.log('modelId', modelId);
				const model = resolveTarget(modelId);

				if (model) {
					// If there are image files, check if model is vision capable unless an image tool owns the request.
					const hasImages = createMessagesList(_history, parentId).some((message) =>
						message.files?.some(
							(file) => file.type === 'image' || (file?.content_type ?? '').startsWith('image/')
						)
					);

					if (
						hasImages &&
						!(model.info?.meta?.capabilities?.vision ?? true) &&
						!requestFeatures?.stable_diffusion &&
						!requestFeatures?.video_generation && !requestFeatures?.model3d_generation
					) {
						toast.error(
							$i18n.t('Model {{modelName}} is not vision capable', {
								modelName: model.name ?? model.id
							})
						);
					}

					let responseMessageId =
						responseMessageIds[`${modelId}-${modelIdx ? modelIdx : _modelIdx}`];
					const chatEventEmitter = await getChatEventEmitter(model.id, _chatId);

					await sendMessageSocket(
						model,
						messages && messages.length > 0
							? messages
							: createMessagesList(_history, responseMessageId),
						_history,
						responseMessageId,
						_chatId,
						requestFeatures
					);

					if (chatEventEmitter) clearInterval(chatEventEmitter);
				} else {
					toast.error($i18n.t(`Model {{modelId}} not found`, { modelId }));
				}
			})
		);

		currentChatPage.set(1);
		chats.set(await getChatList(localStorage.token, $currentChatPage));
	};

	const getFeatures = () => {
		const effectiveDeepSearchEnabled =
			deepSearchEnabled &&
			!webSearchEnabled &&
			!learningEnabled &&
			!stableDiffusionEnabled &&
			!musicGenerationEnabled &&
			!videoGenerationEnabled &&
			selectedToolIds.length === 0;

		let features: Record<string, any> = {};

		if ($config?.features)
			features = {
				voice: $showCallOverlay,
				web_search:
					$config?.features?.enable_web_search &&
					($user?.role === 'admin' || $user?.permissions?.features?.web_search)
						? webSearchEnabled || effectiveDeepSearchEnabled
						: false,
				deep_search:
					$config?.features?.enable_web_search &&
					($user?.role === 'admin' || $user?.permissions?.features?.web_search)
						? effectiveDeepSearchEnabled
						: false,
				guided_learning: learningEnabled,
				file_generation:
					fileGenerationEnabled &&
					!webSearchEnabled &&
					!model3dEnabled &&
					!learningEnabled &&
					!deepSearchEnabled &&
					!stableDiffusionEnabled &&
					!musicGenerationEnabled &&
					!videoGenerationEnabled,
				stable_diffusion:
					$config?.features?.enable_stable_diffusion &&
					($user?.role === 'admin' || $user?.permissions?.features?.stable_diffusion)
						? stableDiffusionEnabled
						: false,
				stable_diffusion_quality: stableDiffusionQuality,
				stable_diffusion_style: stableDiffusionStyle,
				...(stableDiffusionQuality === 'qwen_image_2s' ? { stable_diffusion_mode_options: stableDiffusionModeOptions } : {}),
				stable_diffusion_resolution:
					['qwen_image_2s', 'qwen_image_2_1_official'].includes(stableDiffusionQuality) &&
					files.some(
						(file) => file?.type === 'image' || (file?.content_type ?? '').startsWith('image/')
					)
						? 'auto'
						: stableDiffusionResolution,
				music_generation:
					$config?.features?.enable_music_generation &&
					($user?.role === 'admin' || $user?.permissions?.features?.music_generation)
						? musicGenerationEnabled
						: false,
				model3d_generation: model3dEnabled && $user?.role === 'admin' && !!$config?.features?.enable_model3d_generation,
				...(model3dEnabled ? {model3d_quality: model3dQuality} : {}),
				video_generation:
					$config?.features?.enable_video_generation &&
					($user?.role === 'admin' || $user?.permissions?.features?.video_generation)
						? videoGenerationEnabled
						: false,
				video_generation_model: normalizeVideoGenerationModel(videoGenerationModel),
				video_generation_resolution: $mobile ? '352p' : videoGenerationResolution,
				video_generation_duration: $mobile ? '5s' : videoGenerationDuration,
				video_generation_aspect_ratio: videoGenerationAspectRatio
			};

		const currentModels = atSelectedModel?.id ? [atSelectedModel.id] : selectedModels;

		if (
			currentModels.filter(
				(model) => $models.find((m) => m.id === model)?.info?.meta?.capabilities?.web_search ?? true
			).length === currentModels.length
		) {
			if ($config?.features?.enable_web_search && ($settings?.webSearch ?? false) === 'always') {
				features = { ...features, web_search: true };
			}
		}

		if ($settings?.memory ?? false) {
			features = { ...features, memory: true };
		}

		return features;
	};

	const currentModelsUseLlamaCpp = () => {
		const currentModels = atSelectedModel?.id ? [atSelectedModel.id] : selectedModels;
		return (
			currentModels.length > 0 &&
			currentModels.every(
				(modelId) => $models.find((model) => model.id === modelId)?.owned_by === 'llamacpp'
			)
		);
	};

	const currentModelsExplicitlyToggleReasoning = () => {
		const currentModels = atSelectedModel?.id ? [atSelectedModel.id] : selectedModels;
		return (
			currentModels.length > 0 &&
			currentModels.every((modelId) => {
				const model = $models.find((item) => item.id === modelId);
				return (
					model?.owned_by !== 'llamacpp' &&
					model?.info?.meta?.capabilities?.toggle_reasoning === true &&
					model?.info?.meta?.defaultFeatureIds?.includes('toggle_reasoning')
				);
			})
		);
	};

	const getStopTokens = () => {
		const stop = params?.stop ?? $settings?.params?.stop;
		if (!stop) return undefined;

		const tokens = Array.isArray(stop) ? stop : stop.split(',').map((s) => s.trim());

		return tokens
			.filter(Boolean)
			.map((token) => decodeURIComponent(JSON.parse(`"${token.replace(/"/g, '\\"')}"`)));
	};

	const CHAT_SOCKET_READY_TIMEOUT_MS = 20000;

	const isChatSocketReady = (chatSocket: any) => {
		return Boolean(chatSocket?.connected && chatSocket?.id);
	};

	const waitForChatSocketReady = async (): Promise<string> => {
		const currentSocket = get(socket);
		if (isChatSocketReady(currentSocket)) {
			return currentSocket.id;
		}

		return await new Promise<string>((resolve, reject) => {
			let settled = false;
			let attachedSocket: any = null;
			let unsubscribe: Unsubscriber | null = null;
			let timeoutId: ReturnType<typeof setTimeout> | null = null;

			const detachSocket = () => {
				if (attachedSocket) {
					attachedSocket.off('connect', handleConnect);
				}
			};

			const cleanup = () => {
				detachSocket();
				unsubscribe?.();
				if (timeoutId) {
					clearTimeout(timeoutId);
				}
			};

			const finish = (socketId?: string, error?: Error) => {
				if (settled) return;
				settled = true;
				cleanup();
				if (error) {
					reject(error);
				} else {
					resolve(socketId ?? '');
				}
			};

			const resolveIfReady = (nextSocket = attachedSocket) => {
				if (isChatSocketReady(nextSocket)) {
					finish(nextSocket.id);
					return true;
				}
				return false;
			};

			function handleConnect() {
				resolveIfReady(attachedSocket);
			}

			const attachSocket = (nextSocket: any) => {
				if (settled || attachedSocket === nextSocket) {
					resolveIfReady(nextSocket);
					return;
				}

				detachSocket();
				attachedSocket = nextSocket;

				if (!nextSocket || resolveIfReady(nextSocket)) {
					return;
				}

				nextSocket.on('connect', handleConnect);
			};

			timeoutId = setTimeout(() => {
				finish(
					undefined,
					new Error(
						$i18n.t('Could not connect to the backend. Check that it is running and try again.')
					)
				);
			}, CHAT_SOCKET_READY_TIMEOUT_MS);

			unsubscribe = socket.subscribe(attachSocket);
		});
	};

	const sendMessageSocket = async (
		model,
		_messages,
		_history,
		responseMessageId,
		_chatId,
		requestFeatures: Record<string, any> | null = null,
		continuing = false
	) => {
		const responseMessage = _history.messages[responseMessageId];
		const userMessage = _history.messages[responseMessage.parentId];
		const requestContextWindow = getUsageContextWindow({
			context_window: resolveLocalModelSelection(model.id)?.model?.llamacpp?.n_ctx
		});
		if (requestContextWindow !== null) {
			responseMessage.context_window = requestContextWindow;
			if (_chatId === $chatId && history.messages[responseMessageId]) {
				history.messages[responseMessageId].context_window = requestContextWindow;
			}
		}
		const effectiveRequestFeatures = normalizeLearningRequestFeatures(snapshotVideoRequestFeatures(requestFeatures ?? getFeatures(), $mobile));
		const isVisualMediaRequest = Boolean(
			effectiveRequestFeatures?.stable_diffusion || effectiveRequestFeatures?.video_generation || effectiveRequestFeatures?.model3d_generation
		);
		responseMessage.token_usage_eligible = !isVisualMediaRequest;

		let socketId = '';
		try {
			socketId = await waitForChatSocketReady();
		} catch (error) {
			const errorMessage =
				error instanceof Error
					? error.message
					: $i18n.t('Could not connect to the backend. Try again.');

			toast.error(errorMessage);
			responseMessage.error = { content: errorMessage };
			responseMessage.done = true;
			releaseGeneratingMessageAnchor(responseMessageId);
			history.messages[responseMessageId] = responseMessage;
			history.currentId = responseMessageId;
			taskIds = null;

			await tick();
			await scrollToMessageTop(responseMessageId);
			return;
		}

		if ($temporaryChatEnabled && (!_chatId || _chatId === 'local:undefined')) {
			_chatId = `local:${socketId}`;
			await chatId.set(_chatId);
		}

		const chatMessageFiles = _messages
			.filter((message) => message.files)
			.flatMap((message) => message.files);

		// Filter chatFiles to only include files that are in the chatMessageFiles
		chatFiles = chatFiles.filter((item) => {
			const fileExists = chatMessageFiles.some((messageFile) => messageFile.id === item.id);
			return fileExists;
		});

		let files = structuredClone(chatFiles);
		files.push(
			...(userMessage?.files ?? []).filter(
				(item) =>
					['doc', 'text', 'note', 'chat', 'collection'].includes(item.type) ||
					(item.type === 'file' && !(item?.content_type ?? '').startsWith('image/'))
			)
		);
		// Remove duplicates
		files = files.filter(
			(item, index, array) =>
				array.findIndex((i) => JSON.stringify(i) === JSON.stringify(item)) === index
		);

		if (effectiveRequestFeatures?.music_generation) {
			await anchorMusicGeneration(userMessage.id, responseMessageId);
		} else if (anchoredGeneratingMessageId !== responseMessageId) {
			if (isVisualMediaRequest) {
				await anchorVisualMediaGeneration(userMessage.id, responseMessageId);
			} else {
				await anchorGeneratingMessageTop(responseMessageId);
			}
		}
		const wasAnchoredByThisSend = anchoredGeneratingMessageId === responseMessageId;
		eventTarget.dispatchEvent(
			new CustomEvent('chat:start', {
				detail: {
					id: responseMessageId
				}
			})
		);
		await tick();

		let userLocation;
		if (!effectiveRequestFeatures.guided_learning && $settings?.userLocation) {
			userLocation = await getAndUpdateUserLocation(localStorage.token).catch((err) => {
				console.error(err);
				return undefined;
			});
		}

		const stream = $settings?.streamResponse ?? true;

		let messages = [
			params?.system || $settings.system
				? {
						role: 'system',
						content: `${params?.system ?? $settings?.system ?? ''}`
					}
				: undefined,
			..._messages.map((message) => ({
				...message,
				content: processDetails(message.content),
				// Include output for temp chats (backend will use it and strip before LLM)
				...(message.output ? { output: message.output } : {})
			}))
		].filter((message) => message);

		messages = messages
			.map((message, idx, arr) => {
				const imageFiles = (message?.files ?? []).filter(
					(file) => file.type === 'image' || (file?.content_type ?? '').startsWith('image/')
				);

				return {
					role: message.role,
					...(continuing && idx === arr.length - 1 && message.output ? { output: message.output } : {}),
					...(message.role === 'user' && imageFiles.length > 0
						? {
								content: [
									{
										type: 'text',
										text: message?.merged?.content ?? message.content
									},
									...imageFiles.map((file) => ({
										type: 'image_url',
										image_url: {
											url: file.url
										}
									}))
								]
							}
						: {
								content: message?.merged?.content ?? message.content
							})
				};
			})
			.filter((message) => message?.role === 'user' || message?.content?.trim());

		const toolIds = [];
		const toolServerIds = [];

		for (const toolId of selectedToolIds) {
			if (toolId.startsWith('direct_server:')) {
				let serverId = toolId.replace('direct_server:', '');
				// Check if serverId is a number
				if (!isNaN(parseInt(serverId))) {
					toolServerIds.push(parseInt(serverId));
				} else {
					toolServerIds.push(serverId);
				}
			} else {
				toolIds.push(toolId);
			}
		}

		// Parse skill mentions (<$skillId|label>) from user messages
		const skillMentionRegex = /<\$([^|>]+)\|?[^>]*>/g;
		const skillIds = [];
		for (const message of messages) {
			const content =
				typeof message.content === 'string' ? message.content : (message.content?.[0]?.text ?? '');
			for (const match of content.matchAll(skillMentionRegex)) {
				if (!skillIds.includes(match[1])) {
					skillIds.push(match[1]);
				}
			}
		}

		// Strip skill mentions from message content
		if (skillIds.length > 0) {
			messages = messages.map((message) => {
				if (typeof message.content === 'string') {
					return {
						...message,
						content: message.content.replace(/<\$[^>]+>/g, '').trim()
					};
				} else if (Array.isArray(message.content)) {
					return {
						...message,
						content: message.content.map((part) =>
							part.type === 'text'
								? { ...part, text: part.text.replace(/<\$[^>]+>/g, '').trim() }
								: part
						)
					};
				}
				return message;
			});
		}

		// Use the user-selected terminal from the dropdown
		const activeTerminalId = $selectedTerminalId ?? null;

		const pending = { stopped: false };
		awaitingTaskId.set(responseMessageId, pending);
		const res = await generateOpenAIChatCompletion(
			localStorage.token,
			{
				stream: stream,
				model: model.id,
				messages: messages,
				params: {
					...$settings?.params,
					...params,
					...(currentModelsUseLlamaCpp()
						? {
								reasoning_mode: thinkingEnabled ? 'reasoning' : 'quick',
								context_compaction: getContextCompactionPreference(),
								reasoning_extended: thinkingExtendedEnabled,
								reasoning_unlimited: thinkingUnlimitedEnabled
							}
						: currentModelsExplicitlyToggleReasoning()
							? { reasoning_extended: thinkingExtendedEnabled }
							: {}),
					stop: getStopTokens(),
					...(!thinkingEnabled &&
					!currentModelsUseLlamaCpp() &&
					currentModelsExplicitlyToggleReasoning()
						? { no_think: true }
						: {})
				},

				files: (files?.length ?? 0) > 0 ? files : undefined,

				tool_ids: toolIds.length > 0 ? toolIds : undefined,
				skill_ids: skillIds.length > 0 ? skillIds : undefined,
				terminal_id: effectiveRequestFeatures.guided_learning ? undefined : activeTerminalId ?? undefined,
				tool_servers: effectiveRequestFeatures.guided_learning ? [] : [
					...($toolServers ?? []).filter(
						(server, idx) => toolServerIds.includes(idx) || toolServerIds.includes(server?.id)
					),
					// Direct terminal servers — always included when enabled (not routed through selectedToolIds)
					...($terminalServers ?? []).filter((t) => !t.id)
				],
				features: effectiveRequestFeatures,
				variables: {
					...getPromptVariables(
						$user?.name,
						$settings?.userLocation ? userLocation : undefined,
						$user?.email
					)
				},
				model_item: $models.find((m) => m.id === model.id),

				session_id: socketId,
				chat_id: _chatId,

				id: responseMessageId,
				parent_id: userMessage?.id ?? null,
				parent_message: userMessage,
				...(continuing ? { continue_response: true, continuation_content: responseMessage.content } : {}),

				background_tasks: {
					...(!$temporaryChatEnabled &&
					(messages.length == 1 ||
						(messages.length == 2 &&
							messages.at(0)?.role === 'system' &&
							messages.at(1)?.role === 'user')) &&
					(selectedModels[0] === model.id || atSelectedModel !== undefined)
						? {
								title_generation: false
							}
						: {}),
					follow_up_generation: false
				},

				...(stream && (model.info?.meta?.capabilities?.usage ?? false)
					? {
							stream_options: {
								include_usage: true
							}
						}
					: {})
			},
			`${NEVEAI_BASE_URL}/api`,
			() => Boolean(history.messages[responseMessageId]) && history.messages[responseMessageId].done !== true
		).catch(async (error) => {
			if (_chatId !== $chatId || pending.stopped) return null;
			console.log(error);

			let errorMessage = error;
			if (error?.error?.message) {
				errorMessage = error.error.message;
			} else if (error?.message) {
				errorMessage = error.message;
			}

			if (typeof errorMessage === 'object') {
				errorMessage = $i18n.t(`Uh-oh! There was an issue with the response.`);
			}
			errorMessage = normalizeContextSizeErrorMessage(errorMessage);

			toast.error(`${errorMessage}`);
			responseMessage.error = {
				content: error
			};

			responseMessage.done = true;
			releaseGeneratingMessageAnchor(responseMessageId);

			history.messages[responseMessageId] = responseMessage;
			history.currentId = responseMessageId;

			return null;
		});

		awaitingTaskId.delete(responseMessageId);
		if (pending.stopped) {
			if (res?.task_id) await stopTask(localStorage.token, res.task_id).catch(error => toast.error(String(error)));
			return;
		}
		if (_chatId !== $chatId) return;
		if (res) {
			if (res.error) {
				await handleOpenAIError(res.error, responseMessage);
			} else {
				if (taskIds) {
					taskIds.push(res.task_id);
				} else {
					taskIds = [res.task_id];
				}
			}
		}

		await tick();
		const latestResponseMessage = history.messages[responseMessageId] ?? responseMessage;
		if (
			!wasAnchoredByThisSend &&
			latestResponseMessage?.done !== true &&
			anchoredGeneratingMessageId !== responseMessageId
		) {
			await scrollToMessageTop(responseMessageId);
		} else {
			scheduleScrollStateUpdate({ updateAutoScroll: !anchoredGeneratingMessageId });
		}
	};

	const handleOpenAIError = async (error, responseMessage) => {
		let errorMessage = '';
		let innerError;

		if (error) {
			innerError = error;
		}

		console.error(innerError);
		if ('detail' in innerError) {
			// FastAPI error
			errorMessage = innerError.detail;
		} else if ('error' in innerError) {
			// OpenAI error
			if ('message' in innerError.error) {
				errorMessage = innerError.error.message;
			} else {
				errorMessage = innerError.error;
			}
		} else if ('message' in innerError) {
			// OpenAI error
			errorMessage = innerError.message;
		}
		errorMessage = normalizeContextSizeErrorMessage(errorMessage);
		toast.error(errorMessage);

		responseMessage.error = {
			content: $i18n.t(`Uh-oh! There was an issue with the response.`) + '\n' + errorMessage
		};
		responseMessage.done = true;
		releaseGeneratingMessageAnchor(responseMessage.id);

		if (responseMessage.statusHistory) {
			responseMessage.statusHistory = responseMessage.statusHistory.filter(
				(status) => status.action !== 'knowledge_search'
			);
		}

		history.messages[responseMessage.id] = responseMessage;
	};

	const stopResponse = async () => {
		cancelBottomNavigation?.();
		const viewport = messagesContainerElement;
		const stoppedTop = viewport?.scrollTop;
		// Commit the last buffered frame before ending the stream. Dropping it here leaves
		// partially rendered Markdown (especially an open code fence) in the DOM until reload.
		if (_flushRAF) {
			cancelAnimationFrame(_flushRAF);
			_flushRAF = null;
		}
		for (const [messageId, bufferedContent] of _contentBuffers) {
			const message = history?.messages?.[messageId];
			if (!message) continue;
			message.content = bufferedContent;
			message.done = true;
			history.messages[messageId] = message;
			releaseGeneratingMessageAnchor(messageId);
		}
		_contentBuffers.clear();

		const currentResponse = history?.messages?.[history.currentId];
		for (const id of history.messages[currentResponse?.parentId]?.childrenIds ?? []) {
			const pending = awaitingTaskId.get(id);
			if (pending) pending.stopped = true;
		}
		if (currentResponse?.role === 'assistant' && currentResponse.done !== true) {
			currentResponse.done = true;
			history.messages[currentResponse.id] = currentResponse;
			releaseGeneratingMessageAnchor(currentResponse.id);
		}

		if (generating) {
			generating = false;
			generationController?.abort();
			generationController = null;
		}

		if (viewport && stoppedTop !== undefined) {
			// Settle the finalized Markdown and controls before restoring the reading position.
			flushSync();
			if (getMessagesMaxScrollTop() + 0.5 < stoppedTop) {
				void fitGenerationSpacerToViewport(stoppedTop, true);
				flushSync();
			}
			setGenerationSpacerScrollLimit(stoppedTop);
			viewport.scrollTop = stoppedTop;
			lastMessagesScrollTop = viewport.scrollTop;
		}

		if (musicGenerationEnabled) {
			void fetch(`${NEVEAI_API_BASE_URL}/music-generation/cancel`, {
				method: 'POST',
				headers: {
					Accept: 'application/json',
					...(localStorage.token && { Authorization: `Bearer ${localStorage.token}` })
				}
			}).catch(() => null);
		}

		if (videoGenerationEnabled) {
			void fetch(`${NEVEAI_API_BASE_URL}/video-generation/cancel`, {
				method: 'POST',
				headers: {
					Accept: 'application/json',
					...(localStorage.token && { Authorization: `Bearer ${localStorage.token}` })
				}
			}).catch(() => null);
		}

		const stoppingTasks = taskIds;
		if (stoppingTasks) {
			for (const taskId of stoppingTasks) {
				const res = await stopTask(localStorage.token, taskId).catch((error) => {
					toast.error(`${error}`);
					return null;
				});
			}

			if (taskIds !== stoppingTasks) return;
			taskIds = null;

			const responseMessage = currentResponse && history?.messages?.[currentResponse.id];
			// Set all response messages to done
			if (responseMessage?.parentId && history.messages[responseMessage.parentId]) {
				for (const messageId of history.messages[responseMessage.parentId].childrenIds) {
					history.messages[messageId].done = true;
					releaseGeneratingMessageAnchor(messageId);
				}
			}

			if (responseMessage) history.messages[responseMessage.id] = responseMessage;
		}
	};

	const submitMessage = async (parentId, prompt) => {
		let userPrompt = prompt;
		let userMessageId = uuidv4();

		let userMessage = {
			id: userMessageId,
			parentId: parentId,
			childrenIds: [],
			role: 'user',
			content: userPrompt,
			models: selectedModels,
			timestamp: Math.floor(Date.now() / 1000) // Unix epoch
		};

		if (parentId !== null) {
			history.messages[parentId].childrenIds = [
				...history.messages[parentId].childrenIds,
				userMessageId
			];
		}

		history.messages[userMessageId] = userMessage;
		history.currentId = userMessageId;

		await tick();

		await sendMessage(history, userMessageId);
	};

	const regenerateResponse = async (message, suggestionPrompt = null) => {
		console.log('regenerateResponse');

		if (history.currentId) {
			let userMessage = history.messages[message.parentId];

			if (!userMessage) {
				toast.error($i18n.t('Parent message not found'));
				return;
			}

			if (!suggestionPrompt) {
				const modelId = message?.selectedModelId ?? message.model;
				const media = standaloneMedia(userMessage.standalone_media_features);
				const model = media?.id === modelId ? media : $models.find((m) => m.id === (modelId === legacyLearningId ? selectedModels[0] : modelId));

				if (!model) {
					toast.error($i18n.t(`Model {{modelId}} not found`, { modelId }));
					return;
				}

				const videoRequestFeatures = getVideoGenerationFeatures(message) ?? getVideoGenerationFeatures(userMessage);
				const generatedAction = message?.statusHistory?.some((status: any) => status.action === 'model3d_generation')
					? 'model3d_generation' : videoRequestFeatures || message?.statusHistory?.some(
					(status: any) => status.action === 'video_generation'
				)
					? 'video_generation'
					: message?.statusHistory?.some((status: any) => status.action === 'music_generation')
						? 'music_generation'
						: message?.statusHistory?.some((status: any) => status.action === 'stable_diffusion')
							? 'stable_diffusion'
							: null;
				const previousMediaState = {
					stableDiffusionEnabled,
					musicGenerationEnabled,
					videoGenerationEnabled,
					model3dEnabled,
					stableDiffusionQuality,
					videoGenerationModel,
					stableDiffusionStyle,
					stableDiffusionResolution,
					stableDiffusionModeOptions,
					videoGenerationResolution,
					videoGenerationDuration,
					videoGenerationAspectRatio
				};

				if (generatedAction) {
					stableDiffusionEnabled = generatedAction === 'stable_diffusion';
					musicGenerationEnabled = generatedAction === 'music_generation';
					videoGenerationEnabled = generatedAction === 'video_generation';
					model3dEnabled = generatedAction === 'model3d_generation';
					if (generatedAction === 'stable_diffusion') {
						const generatedQuality = message?.statusHistory?.find(
							(status: any) => status.action === 'stable_diffusion'
						)?.quality;
						if (['qwen_image_2s', 'qwen_image_2_1_official'].includes(generatedQuality)) {
							stableDiffusionQuality = generatedQuality;
						}
						stableDiffusionStyle =
							message?.statusHistory?.find((status: any) => status.action === 'stable_diffusion')
								?.style ?? stableDiffusionStyle;
						stableDiffusionResolution =
							message?.statusHistory?.find((status: any) => status.action === 'stable_diffusion')
								?.resolution ?? stableDiffusionResolution;
						stableDiffusionModeOptions = message?.statusHistory?.find((status: any) => status.action === 'stable_diffusion')?.mode_options ?? { mode: 'normal' };
					}
					if (generatedAction === 'video_generation') {
						videoGenerationModel = normalizeVideoGenerationModel(videoRequestFeatures?.video_generation_model);
						const videoStatus = message?.statusHistory?.find(
							(status: any) => status.action === 'video_generation'
						);
						videoGenerationResolution = videoRequestFeatures?.video_generation_resolution ?? videoStatus?.resolution ?? videoGenerationResolution;
						videoGenerationDuration = videoRequestFeatures?.video_generation_duration ?? videoStatus?.duration ?? videoGenerationDuration;
						videoGenerationAspectRatio = videoRequestFeatures?.video_generation_aspect_ratio ?? videoStatus?.aspect_ratio ?? videoGenerationAspectRatio;
					}
				}

				const mediaRequestFeatures = userMessage.guided_learning || modelId === legacyLearningId ? { guided_learning: true } : media?.id===modelId ? structuredClone(userMessage.standalone_media_features) :
					generatedAction === 'model3d_generation' || generatedAction === 'video_generation' || (generatedAction === 'stable_diffusion' && stableDiffusionQuality === 'qwen_image_2s')
						? structuredClone(getFeatures()) : null;
				if (mediaRequestFeatures && generatedAction === 'model3d_generation') {
					const original = message.statusHistory?.find((s) => s.action === generatedAction);
					mediaRequestFeatures.model3d_quality = normalizeModel3dQuality(original?.quality ?? userMessage.standalone_media_features?.model3d_quality);
				}
				try {
					if (!standaloneMedia(mediaRequestFeatures) && !(await ensureLocalModelsReady([model.id]))) {
						return;
					}

					stopContentFlush(message.id);

					const responseMessage = {
						...history.messages[message.id],
						...(modelId === legacyLearningId ? { model: model.id, modelName: model.name, selectedModelId: model.id } : {}),
						...(generatedAction === 'video_generation' ? { video_generation_features: structuredClone(mediaRequestFeatures) } : {}),
						content: '',
						done: false,
						error: undefined,
						files: undefined,
						sources: undefined,
						citations: undefined,
						usage: undefined,
						output: undefined,
						originalContent: undefined,
						lastSentence: undefined,
						statusHistory: undefined,
						timestamp: Math.floor(Date.now() / 1000)
					};

					history.messages[message.id] = responseMessage;
					history.currentId = message.id;
					history = history;

					await tick();
					if (generatedAction === 'stable_diffusion' || generatedAction === 'video_generation' || generatedAction === 'model3d_generation') {
						await anchorVisualMediaGeneration(userMessage.id, message.id);
					} else if (generatedAction === 'music_generation') {
						await anchorMusicGeneration(userMessage.id, message.id);
					} else {
						await anchorGeneratingMessageTop(userMessage.id, message.id, {
							topOffset: USER_MESSAGE_ANCHOR_TOP_OFFSET_PX,
							stabilizeAcrossFrames: false
						});
					}
					await saveChatHandler($chatId, history);

					const chatEventEmitter = await getChatEventEmitter(model.id, $chatId);
					const _history = structuredClone(history);

					await sendMessageSocket(
						model,
						createMessagesList(_history, message.id),
						_history,
						message.id,
						$chatId,
						mediaRequestFeatures
					);

					if (chatEventEmitter) clearInterval(chatEventEmitter);

					currentChatPage.set(1);
					chats.set(await getChatList(localStorage.token, $currentChatPage));
					return;
				} finally {
					if (generatedAction) {
						stableDiffusionEnabled = previousMediaState.stableDiffusionEnabled;
						musicGenerationEnabled = previousMediaState.musicGenerationEnabled;
						videoGenerationEnabled = previousMediaState.videoGenerationEnabled;
						model3dEnabled = previousMediaState.model3dEnabled;
						videoGenerationModel = previousMediaState.videoGenerationModel;
						stableDiffusionQuality = previousMediaState.stableDiffusionQuality;
						stableDiffusionStyle = previousMediaState.stableDiffusionStyle;
						stableDiffusionResolution = previousMediaState.stableDiffusionResolution;
						stableDiffusionModeOptions = previousMediaState.stableDiffusionModeOptions;
						videoGenerationResolution = previousMediaState.videoGenerationResolution;
						videoGenerationDuration = previousMediaState.videoGenerationDuration;
						videoGenerationAspectRatio = previousMediaState.videoGenerationAspectRatio;
					}
				}
			}

			const retryModelIds =
				message.model !== legacyLearningId && (userMessage?.models ?? [...selectedModels]).length > 1
					? [message?.selectedModelId ?? message.model]
					: selectedModels;

			if (!(await ensureLocalModelsReady(retryModelIds))) {
				return;
			}

			await sendMessage(history, userMessage.id, {
				...(message.model === legacyLearningId ? { features: { guided_learning: true } } : {}),
				...(suggestionPrompt
					? {
							messages: [
								...createMessagesList(history, message.id),
								{
									role: 'user',
									content: suggestionPrompt
								}
							]
						}
					: {}),
				...(message.model !== legacyLearningId && (userMessage?.models ?? [...selectedModels]).length > 1
					? {
							// If multiple models are selected, use the model from the message
							modelId: message.model,
							modelIdx: message.modelIdx
						}
					: {})
			});
		}
	};

	const continueResponse = async () => {
		console.log('continueResponse');
		const _chatId = JSON.parse(JSON.stringify($chatId));

		if (history.currentId && history.messages[history.currentId].done == true) {
			const responseMessage = history.messages[history.currentId];
			const legacyLesson = responseMessage.model === legacyLearningId;
			const model = $models.find((m) => m.id === (legacyLesson ? selectedModels[0] : responseMessage.selectedModelId ?? responseMessage.model));

			if (model) {
				if (!(await ensureLocalModelsReady([model.id]))) {
					return;
				}

				anchorContinuingMessage(responseMessage.id);
				if (legacyLesson) Object.assign(responseMessage, { model: model.id, modelName: model.name, selectedModelId: model.id });
				responseMessage.done = false;
				await tick();

				await sendMessageSocket(
					model,
					createMessagesList(history, responseMessage.id),
					history,
					responseMessage.id,
					_chatId,
					legacyLesson || history.messages[responseMessage.parentId]?.guided_learning ? { guided_learning: true } : null,
					true
				);
			} else {
				toast.error(
					$i18n.t(`Model {{modelId}} not found`, {
						modelId: responseMessage?.selectedModelId ?? responseMessage.model
					})
				);
			}
		}
	};

	const mergeResponses = async (messageId, responses, _chatId) => {
		console.log('mergeResponses', messageId, responses);
		const message = history.messages[messageId];
		const mergedResponse = {
			status: true,
			content: ''
		};
		message.merged = mergedResponse;
		history.messages[messageId] = message;
		await anchorGeneratingMessageTop(messageId);

		try {
			generating = true;
			const [res, controller] = await generateMoACompletion(
				localStorage.token,
				message.model ?? '',
				message.parentId ? history.messages[message.parentId].content : '',
				responses
			);

			if (res && res.ok && res.body && generating) {
				generationController = controller as AbortController;
				const textStream = await createOpenAITextStream(
					res.body,
					Boolean($settings?.splitLargeChunks ?? false)
				);
				for await (const update of textStream) {
					const { value, done, sources, error, usage } = update;
					if (error || done) {
						generating = false;
						generationController = null;
						break;
					}

					if (mergedResponse.content == '' && value == '\n') {
						continue;
					} else {
						mergedResponse.content += value;
						history.messages[messageId] = message;
					}

					if (autoScroll) {
						scheduleStreamingAwareScrollToBottom(messageId);
					}
				}

				await saveChatHandler(_chatId, history);
			} else {
				console.error(res);
			}
		} catch (e) {
			console.error(e);
		} finally {
			releaseGeneratingMessageAnchor(messageId);
		}
	};

	const getMessageTextForTitle = (content) => {
		if (typeof content === 'string') return content;
		if (Array.isArray(content)) {
			return content
				.filter((part) => part?.type === 'text' && typeof part?.text === 'string')
				.map((part) => part.text)
				.join(' ');
		}
		return '';
	};

	const getPastedTextTitle = (message) => {
		const pastedFile = message?.files?.find((file) => file?.pastedText === true);
		const content =
			pastedFile?.pastedTextTitle ?? pastedFile?.content ?? pastedFile?.file?.data?.content ?? '';
		return String(content).replace(/\s+/g, ' ').trim().slice(0, 100);
	};

	const getInitialChatTitle = (history) => {
		const firstUserMessage = createMessagesList(history, history.currentId).find(
			(message) => message?.role === 'user'
		);
		const title = (
			getMessageTextForTitle(firstUserMessage?.content).trim() ||
			getPastedTextTitle(firstUserMessage)
		)
			.replace(/<\$[^>]+>/g, '')
			.replace(/\s+/g, ' ')
			.trim();
		return title.length > 100 ? `${title.slice(0, 100)}...` : title;
	};

	const initChatHandler = async (history) => {
		let _chatId = $chatId;

		if (!$temporaryChatEnabled) {
			const initialTitle = getInitialChatTitle(history) || $i18n.t('New Chat');

			chat = await createNewChat(
				localStorage.token,
				{
					id: _chatId,
					title: initialTitle,
					models: selectedModels,
					system: $settings.system ?? undefined,
					params: params,
					history: history,
					messages: createMessagesList(history, history.currentId),
					tags: [],
					timestamp: Date.now()
				},
				$selectedFolder?.id
			);

			_chatId = chat.id;
			await chatId.set(_chatId);

			window.history.replaceState(history.state, '', `/c/${_chatId}`);

			await tick();

			await chats.set(await getChatList(localStorage.token, $currentChatPage));
			currentChatPage.set(1);

			selectedFolder.set(null);
		} else {
			_chatId = `local:${$socket?.id}`; // Use socket id for temporary chat
			await chatId.set(_chatId);
		}
		await tick();

		return _chatId;
	};

	const saveChatHandler = async (_chatId, history) => {
		if ($chatId == _chatId) {
			if (!$temporaryChatEnabled) {
				chat = await updateChatById(localStorage.token, _chatId, {
					models: selectedModels,
					history: history,
					messages: createMessagesList(history, history.currentId),
					params: params,
					files: chatFiles
				});
				currentChatPage.set(1);
				await chats.set(await getChatList(localStorage.token, $currentChatPage));
			}
		}
	};

	const MAX_DRAFT_LENGTH = 5000;
	let saveDraftTimeout: ReturnType<typeof setTimeout> | null = null;

	const saveDraft = async (draft, chatId = null) => {
		if (saveDraftTimeout) {
			clearTimeout(saveDraftTimeout);
		}

		if (draft.prompt !== null && draft.prompt.length < MAX_DRAFT_LENGTH) {
			saveDraftTimeout = setTimeout(async () => {
				await sessionStorage.setItem(
					`chat-input${chatId ? `-${chatId}` : ''}`,
					JSON.stringify(draft)
				);
			}, 500);
		} else {
			sessionStorage.removeItem(`chat-input${chatId ? `-${chatId}` : ''}`);
		}
	};

	const clearDraft = async (chatId = null) => {
		if (saveDraftTimeout) {
			clearTimeout(saveDraftTimeout);
		}
		await sessionStorage.removeItem(`chat-input${chatId ? `-${chatId}` : ''}`);
	};

	const moveChatHandler = async (chatId, folderId) => {
		if (chatId && folderId) {
			const res = await updateChatFolderIdById(localStorage.token, chatId, folderId).catch(
				(error) => {
					toast.error(`${error}`);
					return null;
				}
			);

			if (res) {
				currentChatPage.set(1);
				await chats.set(await getChatList(localStorage.token, $currentChatPage));
				await pinnedChats.set(await getPinnedChatList(localStorage.token));

				toast.success($i18n.t('Chat moved successfully'));
			}
		} else {
			toast.error($i18n.t('Failed to move chat'));
		}
	};
</script>

<audio id="audioElement" src="" style="display: none;"></audio>

<EventConfirmDialog
	bind:show={showEventConfirmation}
	title={eventConfirmationTitle}
	message={eventConfirmationMessage}
	input={eventConfirmationInput}
	inputPlaceholder={eventConfirmationInputPlaceholder}
	inputValue={eventConfirmationInputValue}
	inputType={eventConfirmationInputType}
	on:confirm={(e) => {
		if (e.detail) {
			eventCallback(e.detail);
		} else {
			eventCallback(true);
		}
	}}
	on:cancel={() => {
		eventCallback(false);
	}}
/>

<div
	class="relative h-screen max-h-[100dvh] w-full max-w-full flex flex-col dark:bg-black"
	id="chat-container"
>
	{#if !loading}
		<div
			in:fade={{ duration: 50 }}
			class="w-full h-full flex flex-col"
			class:invisible={!loadedChatViewportReady}
		>
			{#if $selectedFolder && $selectedFolder?.meta?.background_image_url}
				<div
					class="absolute top-0 left-0 w-full h-full bg-cover bg-center bg-no-repeat"
					style="background-image: url({$selectedFolder?.meta?.background_image_url})  "
				/>

				<div
					class="absolute top-0 left-0 w-full h-full bg-linear-to-t from-white to-white/85 dark:from-black dark:to-black/90 z-0"
				/>
			{/if}

			<PaneGroup direction="horizontal" class="w-full h-full">
				<Pane
					defaultSize={50}
					minSize={$showArtifacts ? 38 : 30}
					class="h-full flex relative max-w-full flex-col"
				>
					<FilesOverlay show={dragged} />
					<Navbar
						bind:this={navbarElement}
						chat={{
							id: $chatId,
							chat: {
								title: $chatTitle,
								models: selectedModels,
								system: $settings.system ?? undefined,
								params: params,
								history: history,
								timestamp: Date.now()
							}
						}}
						{history}
						bind:selectedModels
						menuEnabled={!!history.currentId}
						{initNewChat}
						{moveChatHandler}
						onSaveTempChat={async () => {
							try {
								if (!history?.currentId || !Object.keys(history.messages).length) {
									toast.error($i18n.t('No conversation to save'));
									return;
								}
								const messages = createMessagesList(history, history.currentId);
								const title =
									messages.find((m) => m.role === 'user')?.content ?? $i18n.t('New Chat');

								const savedChat = await createNewChat(
									localStorage.token,
									{
										id: uuidv4(),
										title: title.length > 50 ? `${title.slice(0, 50)}...` : title,
										models: selectedModels,
										params: params,
										history: history,
										messages: messages,
										timestamp: Date.now()
									},
									null
								);

								if (savedChat) {
									temporaryChatEnabled.set(false);
									chatId.set(savedChat.id);
									chats.set(await getChatList(localStorage.token, $currentChatPage));

									await goto(`/c/${savedChat.id}`);
									toast.success($i18n.t('Conversation saved successfully'));
								}
							} catch (error) {
								console.error('Error saving conversation:', error);
								toast.error($i18n.t('Failed to save conversation'));
							}
						}}
					/>

					<div
						id="chat-pane"
						class="relative flex flex-col flex-auto min-h-0 z-10 w-full @container {history?.currentId ? 'overflow-hidden' : 'overflow-auto'}"
						style="overflow-anchor: none;"
					>
						{#if ($settings?.landingPageMode === 'chat' && !$selectedFolder) || createMessagesList(history, history.currentId).length > 0}
							<div
								class=" pb-2.5 flex flex-col justify-between w-full flex-auto overflow-auto h-0 max-w-full z-10"
								id="messages-container"
								class:reasoning-layout-no-scroll={reasoningScrollbarSuppressed || messageScrollbarHidden}
								bind:this={messagesContainerElement}
								use:stabilizeResidualChatScroll={!generating && !anchoredGeneratingMessageId && generationBottomSpacerHeight === 0 && !accordionNavigationActive}
							style="overflow-anchor: none; scrollbar-gutter: stable both-edges; clip-path: inset(0 0 0.5rem 0);"
								on:wheel|nonpassive={preventMessagesBottomWheelJitter}
								on:pointerdown={beginGenerationSpacerPointerScroll}
								on:pointerup={endGenerationSpacerPointerScroll}
								on:pointercancel={endGenerationSpacerPointerScroll}
								on:pointerleave={endGenerationSpacerPointerScroll}
								on:scroll={(e) => {
									if (accordionNavigationActive) {
										updateScrollStateFromContainer({ updateAutoScroll: false });
										return;
									}
									consumeGenerationSpacerFromUpwardScroll();
									if (clampMessagesBottomWheelJitter()) {
										return;
									}
									if (clampIdleGenerationSpacerScroll()) {
										return;
									}
									updateScrollStateFromContainer();
								}}
							>
								<div class="min-h-full w-full shrink-0 flex flex-col" style="padding-bottom: var(--chat-composer-height, 7rem);" use:observeMessagesContentSize>
									{#if !deferLoadedChatMessages}
										<Messages
											className="h-auto flex pt-8"
											chatId={$chatId}
											bind:history
											bind:autoScroll
											bind:prompt
											setInputText={(text) => {
												messageInput?.setText(text);
											}}
											{selectedModels}
											{atSelectedModel}
											{sendMessage}
											{showMessage}
											{submitMessage}
											{continueResponse}
											{regenerateResponse}
											{mergeResponses}
											{chatActionHandler}
											{addMessages}
											topPadding={true}
											bottomPadding={files.length > 0 && !model3dEnabled && !imageModeOwnsAttachmentSpacing(stableDiffusionEnabled, stableDiffusionQuality, stableDiffusionModeOptions.mode)}
											bottomSpacerHeight={generationBottomSpacerHeight}
											{onSelect}
										/>
									{/if}
								</div>
							</div>

							<div class="chat-composer-overlay absolute inset-x-0 bottom-0 pb-2 z-10 w-full flex flex-col items-center">
								<MessageInput
									bind:this={messageInput}
									{history}
									{taskIds}
									{selectedModels}
									{showScrollToBottomButton}
									onScrollToBottom={scrollToBottomFromInput}
									bind:files
									bind:prompt
									bind:autoScroll
									bind:selectedToolIds
									bind:learningEnabled
									bind:fileGenerationEnabled
									bind:webSearchEnabled
									bind:deepSearchEnabled
									bind:stableDiffusionEnabled
									bind:stableDiffusionQuality
									bind:stableDiffusionStyle
									bind:stableDiffusionResolution
									bind:stableDiffusionModeOptions
									bind:musicGenerationEnabled
									bind:videoGenerationEnabled
									bind:model3dEnabled
									bind:model3dQuality
									bind:videoGenerationModel
									bind:videoGenerationResolution
									bind:videoGenerationDuration
									bind:videoGenerationAspectRatio
									onNativeIntegrationChange={setNativeIntegration}
									bind:thinkingEnabled
									bind:thinkingUnlimitedEnabled
									bind:thinkingExtendedEnabled
									bind:atSelectedModel
									bind:showCommands
									bind:dragged
									{generating}
									sendDisabled={modelLoading}
									{stopResponse}
									{createMessagePair}
									{onUpload}
									{messageQueue}
									onQueueSendNow={async (id) => {
										const item = messageQueue.find((m) => m.id === id);
										if (item) {
											// Remove from queue
											messageQueue = messageQueue.filter((m) => m.id !== id);
											// Stop current generation first
											await stopResponse();
											await tick();
											// Set files and submit
											files = item.files;
											await tick();
											await submitPrompt(item.prompt, { features: item.features ?? null, imageModeDisplay: item.imageModeDisplay });
										}
									}}
									onQueueEdit={(id) => {
										const item = messageQueue.find((m) => m.id === id);
										if (item) {
											// Remove from queue
											messageQueue = messageQueue.filter((m) => m.id !== id);
											// Set files and restore prompt to input
											files = item.files;
											messageInput?.setText(item.prompt);
										}
									}}
									onQueueDelete={(id) => {
										messageQueue = messageQueue.filter((m) => m.id !== id);
									}}
									onChange={(data) => {
										if (!$temporaryChatEnabled) {
											saveDraft(data, $chatId);
										}
									}}
									on:submit={async (e) => {
										clearDraft();
										const submission = typeof e.detail === 'string' ? { prompt: e.detail } : e.detail;
										if (submission.prompt || files.length > 0) {
											await tick();

											submitPrompt(submission.prompt.replaceAll('\n\n', '\n'), { imageModeDisplay: submission.imageModeDisplay });
										}
									}}
								/>

								<div
									class="absolute bottom-1 text-xs text-gray-500 text-center line-clamp-1 right-0 left-0"
								>
									<!-- {$i18n.t('LLMs can make mistakes. Verify important information.')} -->
								</div>
							</div>
						{:else}
							<div class="flex items-center h-full">
								<Placeholder
									{history}
									{selectedModels}
									bind:messageInput
									bind:files
									bind:prompt
									bind:autoScroll
									bind:selectedToolIds
									bind:learningEnabled
									bind:fileGenerationEnabled
									bind:webSearchEnabled
									bind:deepSearchEnabled
									bind:stableDiffusionEnabled
									bind:stableDiffusionQuality
									bind:stableDiffusionStyle
									bind:stableDiffusionResolution
									bind:stableDiffusionModeOptions
									bind:musicGenerationEnabled
									bind:videoGenerationEnabled
									bind:model3dEnabled
									bind:model3dQuality
									bind:videoGenerationModel
									bind:videoGenerationResolution
									bind:videoGenerationDuration
									bind:videoGenerationAspectRatio
									onNativeIntegrationChange={setNativeIntegration}
									bind:thinkingEnabled
									bind:thinkingUnlimitedEnabled
									bind:thinkingExtendedEnabled
									bind:atSelectedModel
									bind:showCommands
									bind:dragged
									sendDisabled={modelLoading}
									{stopResponse}
									{createMessagePair}
									{onSelect}
									{onUpload}
									onChange={(data) => {
										if (!$temporaryChatEnabled) {
											saveDraft(data);
										}
									}}
									on:submit={async (e) => {
										clearDraft();
										const submission = typeof e.detail === 'string' ? { prompt: e.detail } : e.detail;
										if (submission.prompt || files.length > 0) {
											await tick();
											submitPrompt(submission.prompt.replaceAll('\n\n', '\n'), { imageModeDisplay: submission.imageModeDisplay });
										}
									}}
								/>
							</div>
						{/if}
					</div>
				</Pane>

				<ModelSettingsSheet
					bind:params
					selectedModelName={$models.find((m) => m.id === selectedModelIds?.at(0))?.name ??
						selectedModelIds?.at(0) ??
						''}
				/>

				<ChatControls
					bind:this={controlPaneComponent}
					bind:history
					bind:chatFiles
					bind:params
					bind:files
					bind:pane={controlPane}
					chatId={$chatId}
					modelId={selectedModelIds?.at(0) ?? null}
					models={selectedModelIds.reduce((a, e, i, arr) => {
						const model = $models.find((m) => m.id === e);
						if (model) {
							return [...a, model];
						}
						return a;
					}, [])}
					{submitPrompt}
					{stopResponse}
					{showMessage}
					{eventTarget}
				/>
			</PaneGroup>
		</div>
	{/if}
	{#if loading || !loadedChatViewportReady}
		<div class="absolute inset-0 z-20 flex items-center justify-center">
			<OrbitingSpheres className="size-5" />
		</div>
	{/if}
</div>

<style>
	/* Keep hover repaints on the same raster origin as scrolled chat content. */
	#messages-container {
		contain: paint;
	}
	#messages-container::-webkit-scrollbar-thumb {
		visibility: visible;
	}
	#messages-container::-webkit-scrollbar-corner {
		background: transparent;
	}
	#messages-container:global([data-chat-residual-scroll]) {
		overflow-y: hidden;
	}
	@supports not selector(::-webkit-scrollbar) {
		#messages-container.reasoning-layout-no-scroll {
			scrollbar-color: transparent transparent;
		}
	}
	#messages-container.reasoning-layout-no-scroll::-webkit-scrollbar-thumb {
		visibility: hidden;
	}
	.chat-composer-overlay {
		--composer-mask: 255, 255, 255;
		isolation: isolate;
	}
	:global(.dark) .chat-composer-overlay {
		--composer-mask: 0, 0, 0;
	}
	.chat-composer-overlay::before {
		content: '';
		position: absolute;
		inset: -30px var(--chat-scrollbar-gutter, 0.5rem) 0 0;
		z-index: -1;
		pointer-events: none;
		background: linear-gradient(to bottom, rgba(var(--composer-mask), 0), rgba(var(--composer-mask), 0.65) 14px, rgba(var(--composer-mask), 1) 30px);
	}
	::-webkit-scrollbar {
		height: 0.5rem;
		width: 0.5rem;
	}
	@media (max-width: 767px) {
		#messages-container {
			padding-bottom: 0.25rem;
			scrollbar-gutter: auto !important;
		}
		.chat-composer-overlay {
			padding-inline: 0.75rem;
			padding-bottom: max(0.625rem, env(safe-area-inset-bottom, 0px));
		}
		.chat-composer-overlay::before {
			inset-inline: 0;
			inset-block-start: -24px;
			background: linear-gradient(to bottom, rgba(var(--composer-mask), 0), rgba(var(--composer-mask), 0.72) 12px, rgba(var(--composer-mask), 1) 24px);
		}
	}
</style>
