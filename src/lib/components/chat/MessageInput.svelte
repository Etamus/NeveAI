<script lang="ts">
	import { registerInlineImageDisplay } from '$lib/utils/inlineImageDisplay';
	import { isWaitingForHardware, getLastChatUsage, getChatContextWindow, getChatUsageDetails, getUsageTotalTokens } from '$lib/utils/chatUsage';
	import { liveTokenUsage, sharedTokenUsage } from '$lib/utils/liveTokenUsage';
	import { isContextSizeError } from '$lib/utils/contextLimit';
	import { createTokenTotalSampler } from '$lib/utils/tokenTotalSampler';
	import { toast } from 'svelte-sonner';

	import { marked } from 'marked';
	import { v4 as uuidv4 } from 'uuid';
	import dayjs from '$lib/dayjs';
	import duration from 'dayjs/plugin/duration';
	import relativeTime from 'dayjs/plugin/relativeTime';

	dayjs.extend(duration);
	dayjs.extend(relativeTime);

	import { onMount, onDestroy, tick, getContext, createEventDispatcher } from 'svelte';
	import { onChatDropdownDismiss } from '$lib/utils/chatDropdownDismissal';
	import ImageModeSelector from './MessageInput/ImageModeSelector.svelte';
	$: if ($mobile) {
		showImageModeDropdown = false;
	}
	import ImageModeEditor from './MessageInput/ImageModeEditor.svelte';
	import VideoEditSlots from './MessageInput/VideoEditSlots.svelte';
	import type { EditAsset } from '$lib/utils/videoEdit';
	import ImageSwapSlots from './MessageInput/ImageSwapSlots.svelte';
	import Model3dViewSlots from './MessageInput/Model3dViewSlots.svelte';
	import { validModel3dViews } from '$lib/utils/model3dViews';
	import { imageModeDefaults, imageModeFiles, imageModeSourceKey, imageModeIsSwap, imageModeHasEditor, imageModeFileError, imageModeSubmissionError, imageModeSubmission, type ImageModeOptions } from '$lib/utils/imageModes';
	import { preloadImageModeThumbnails } from '$lib/utils/imageModeThumbnails';
	import {attachmentScroller} from '$lib/utils/attachmentScroll';
	import './MessageInput/attachmentStrip.css';

	import {
		filterMediaAttachments,
		getMediaAttachmentPolicy,
		isMediaAttachmentAllowed
	} from '$lib/utils/mediaAttachmentPolicy';
	import { KokoroWorker } from '$lib/workers/KokoroWorker';

	const dispatch = createEventDispatcher();

	import { type Model, mobile, settings, models, config, tools, toolServers, terminalServers, user as _user, showArtifacts, temporaryChatEnabled, chatId } from '$lib/stores';
	import { getChatById } from '$lib/apis/chats';

	import {
		convertHeicToJpeg,
		compressImage,
		createMessagesList,
		extractContentFromFile,
		extractCurlyBraceWords,
		extractInputVariables,
		getAge,
		getCurrentDateTime,
		getFormattedDate,
		getFormattedTime,
		getUserPosition,
		getUserTimezone,
		getWeekday
	} from '$lib/utils';
	import { uploadFile } from '$lib/apis/files';
	import { imageCompressionBounds } from '$lib/utils/imageCompressionBounds';
	import { prepareImageUpload } from '$lib/utils/prepareImageUpload';
	import { generateAutoCompletion } from '$lib/apis';
	import { getSessionUser } from '$lib/apis/auths';
	import { getTools } from '$lib/apis/tools';

	import { fly, slide } from 'svelte/transition';
	import { animateComposerHeight } from '$lib/utils/animateComposerHeight';
	import { composerTextViewport } from '$lib/utils/composerTextViewport';
	import { autoUpdate, computePosition, flip, offset, shift } from '@floating-ui/dom';
	import { NEVEAI_API_BASE_URL, PASTED_TEXT_CHARACTER_LIMIT } from '$lib/constants';

	import { getSuggestionRenderer } from '../common/RichTextInput/suggestions';

	import InputMenu from './MessageInput/InputMenu.svelte';

	import ToolServersModal from './ToolServersModal.svelte';

	import RichTextInput from '../common/RichTextInput.svelte';
	import Tooltip from '../common/Tooltip.svelte';
	import ReasoningDropdown from './MessageInput/ReasoningDropdown.svelte';
	import VideoSettingsDropdown from './MessageInput/VideoSettingsDropdown.svelte';
	import GenerationQualitySelector from './MessageInput/GenerationQualitySelector.svelte';
	import { model3dProfiles, setModel3dQualityPreference, type Model3dQuality } from '$lib/utils/model3dQuality';
	import { getReasoningLevel, getReasoningState, setReasoningLevel, usesReasoningEffort, type ReasoningLevel } from '$lib/utils/reasoningModes';
	import FileItem from '../common/FileItem.svelte';
	import AttachmentRemoveButton from '../common/AttachmentRemoveButton.svelte';
	import Image from '../common/Image.svelte';
	import OrbitingSpheres from '../common/OrbitingSpheres.svelte';

	import XMark from '../icons/XMark.svelte';
	import GlobeAlt from '../icons/GlobeAlt.svelte';
	import EditFile from '$lib/components/icons/EditFile.svelte';
	import ResearchIcon from '../icons/ResearchIcon.svelte';
	import Photo from '../icons/Photo.svelte';
	import ImageIcon from '../icons/Image.svelte';
	import CheckCircle from '../icons/CheckCircle.svelte';
	import MusicNote from '../icons/MusicNote.svelte';
	import Video from '../icons/Video.svelte';
	import Cube from '$lib/components/icons/Cube.svelte';
	import Wrench from '../icons/Wrench.svelte';

	import InputVariablesModal from './MessageInput/InputVariablesModal.svelte';
	import Voice from '../icons/Voice.svelte';
	import Cloud from '../icons/Cloud.svelte';
	import Code from '../icons/Code.svelte';
	import AcademicCap from '../icons/AcademicCap.svelte';
	import TerminalMenu from './MessageInput/TerminalMenu.svelte';
	import Knobs from '../icons/Knobs.svelte';
	import PlusAlt from '../icons/PlusAlt.svelte';
	import Dropdown from '../common/Dropdown.svelte';

	import CommandSuggestionList from './MessageInput/CommandSuggestionList.svelte';
	import ValvesModal from '../workspace/common/ValvesModal.svelte';
	import PageEdit from '../icons/PageEdit.svelte';
	import InputModal from '../common/InputModal.svelte';
	import QueuedMessageItem from './MessageInput/QueuedMessageItem.svelte';
	import { hasPendingPeer } from '$lib/utils/liveChatReplies';

	import type { I18nStore } from '$lib/i18n';
	const i18n = getContext<I18nStore>('i18n');
	const PASTED_TEXT_FULL_CONTEXT_LINE_LIMIT = 1000;
	const STOP_BUTTON_COLORS = 'bg-black text-white hover:bg-gray-900 dark:bg-white dark:text-black dark:hover:bg-gray-100';

	export let onUpload: Function = (e) => {};
	export let onChange: Function = () => {};

	export let createMessagePair: Function;
	export let stopResponse: Function;

	export let autoScroll = false;
	export let showScrollToBottomButton = false;
	export let onScrollToBottom: Function | null = null;
	export let generating = false;
	export let uploadPending = false;

	export let atSelectedModel: Model | undefined = undefined;
	export let selectedModels: string[] = [];

	let selectedModelIds: string[] = [];
	$: selectedModelIds = atSelectedModel !== undefined ? [atSelectedModel.id] : selectedModels;
	$: effortBased = usesReasoningEffort(atSelectedModel ?? $models.find((model) => model.id === selectedModelIds[0]));
	$: responseInProgress = generating || !!(history?.currentId && history?.messages[history.currentId]?.done !== true)
		|| !!(taskIds?.length && hasPendingPeer(history));

	export let history: any;
	export let taskIds = null;

	export let prompt = '';
	export let files: any[] = [];
	export let sendDisabled = false;
	$: activeImageMode = stableDiffusionEnabled && stableDiffusionQuality === 'qwen_image_2s' ? stableDiffusionModeOptions.mode : 'normal';
	$: restoreActive = activeImageMode === 'restore';
	$: imagePromptHidden = model3dEnabled || restoreActive || activeImageMode === 'outpaint';
	$: imageSubmissionError = imageModeSubmissionError({...stableDiffusionModeOptions, mode:activeImageMode}, files);
	let meshSlotsBusy = false;
	let meshSlots: Model3dViewSlots;
	$: attachmentsPending = uploadPending || (model3dEnabled && meshSlotsBusy) || pendingImageAttachments > 0 || files.some(file => file?.status === 'uploading');
	$: canSubmitMessage = !attachmentsPending && !(videoGenerationEnabled && videoEditorMode === 'edit') && (model3dEnabled ? validModel3dViews(files) : (prompt.trim().length > 0 || files.some((file) => file?.pastedText === true) ||
		((restoreActive || imageModeIsSwap(activeImageMode) || activeImageMode === 'outpaint') && !imageModeFileError(activeImageMode, files) && imageModeFiles(files).length > 0)) &&
		(activeImageMode !== 'inpaint' || !!stableDiffusionModeOptions.mask) && !imageSubmissionError);
	$: hasImageAttachment = files.some(
		(file) => file?.type === 'image' || (file?.content_type ?? '').startsWith('image/')
	);
	$: hasComposerAttachmentArea = files.length > 0 || activeImageMode !== 'normal' || model3dEnabled;
	let composerSurface: HTMLDivElement;

	export let selectedToolIds: string[] = [];

	export let webSearchEnabled = false;
	export let deepSearchEnabled = false;
	export let learningEnabled = false;
	export let fileGenerationEnabled = false;
	export let stableDiffusionEnabled = false;
	export let stableDiffusionModeOptions: ImageModeOptions = imageModeDefaults();
	$: if (stableDiffusionEnabled && stableDiffusionQuality === 'qwen_image_2s') void preloadImageModeThumbnails();
	let showImageModeEditor=false;
	$: if (responseInProgress && stableDiffusionEnabled && stableDiffusionQuality === 'qwen_image_2s' && stableDiffusionModeOptions.mode !== 'normal') {
		stableDiffusionModeOptions = imageModeDefaults();
		showImageModeDropdown = false;
	}
	function openImageModeEditor(){closeComposerDropdowns();showImageModeEditor=true;}
	$: if(!imageModeHasEditor(activeImageMode)||!imageModeFiles(files).length)showImageModeEditor=false;
	$: imageSwapActive = imageModeIsSwap(activeImageMode);
	function submitComposer() {
		if (dictation) return;
		if (videoGenerationEnabled && videoEditorMode === 'edit') return;
		const mode = activeImageMode;
		const error = imageSubmissionError;
		if (error) { toast.error($i18n.t(error)); return; }
		if (attachmentsPending) return;
		if (model3dEnabled && !canSubmitMessage) return;
		const submission = imageModeSubmission(mode, model3dEnabled ? '' : prompt, text => $i18n.t(text));
		dispatch('submit', submission.imageModeDisplay ? submission : submission.prompt);
	}
	export let stableDiffusionQuality:

		| 'qwen_image_2s'
		| 'qwen_image_2_1_official' = 'qwen_image_2s';
	export let stableDiffusionStyle: 'none' = 'none';
	const styleOptionsHorizontalScroller = (node: HTMLElement) => {
		let destroyed = false;
		let cleanup = () => {};

		queueMicrotask(() => {
			if (destroyed) return;
			const viewport = node.querySelector<HTMLElement>('[data-style-options-viewport]');
			const track = node.querySelector<HTMLElement>('[data-style-options-track]');
			const thumb = node.querySelector<HTMLElement>('[data-style-options-thumb]');
			if (!viewport || !track || !thumb) return;

			let dragOffset = 0;
			let dragging = false;

			const updateThumb = () => {
				const maxScrollLeft = Math.max(0, viewport.scrollWidth - viewport.clientWidth);
				const trackWidth = track.clientWidth;
				const thumbWidth = Math.max(
					24,
					trackWidth * Math.min(1, viewport.clientWidth / Math.max(1, viewport.scrollWidth))
				);
				const maxThumbLeft = Math.max(0, trackWidth - thumbWidth);
				const thumbLeft = maxScrollLeft
					? (viewport.scrollLeft / maxScrollLeft) * maxThumbLeft
					: 0;
				thumb.style.width = `${thumbWidth}px`;
				thumb.style.transform = `translateX(${thumbLeft}px)`;
				track.setAttribute('aria-valuemax', `${Math.round(maxScrollLeft)}`);
				track.setAttribute('aria-valuenow', `${Math.round(viewport.scrollLeft)}`);
			};

			const scrollFromPointer = (clientX: number) => {
				const trackRect = track.getBoundingClientRect();
				const thumbWidth = thumb.getBoundingClientRect().width;
				const maxThumbLeft = Math.max(0, trackRect.width - thumbWidth);
				const thumbLeft = Math.min(
					maxThumbLeft,
					Math.max(0, clientX - trackRect.left - dragOffset)
				);
				const maxScrollLeft = Math.max(0, viewport.scrollWidth - viewport.clientWidth);
				viewport.scrollLeft = maxThumbLeft ? (thumbLeft / maxThumbLeft) * maxScrollLeft : 0;
			};

			const scrolling = attachmentScroller(viewport);
			let thumbFrame = 0;
			const scheduleThumb = () => {
				if (!thumbFrame) thumbFrame = requestAnimationFrame(() => {
					thumbFrame = 0;
					updateThumb();
				});
			};

			const onPointerDown = (event: PointerEvent) => {
				const thumbRect = thumb.getBoundingClientRect();
				dragOffset = event.target === thumb ? event.clientX - thumbRect.left : thumbRect.width / 2;
				dragging = true;
				track.setPointerCapture(event.pointerId);
				scrollFromPointer(event.clientX);
			};
			const onPointerMove = (event: PointerEvent) => {
				if (dragging) scrollFromPointer(event.clientX);
			};
			const onPointerUp = (event: PointerEvent) => {
				dragging = false;
				if (track.hasPointerCapture(event.pointerId)) track.releasePointerCapture(event.pointerId);
			};
			const onKeyDown = (event: KeyboardEvent) => {
				const step = Math.max(48, viewport.clientWidth / 4);
				if (event.key === 'ArrowLeft') viewport.scrollBy({ left: -step, behavior: 'smooth' });
				else if (event.key === 'ArrowRight') viewport.scrollBy({ left: step, behavior: 'smooth' });
				else if (event.key === 'Home') viewport.scrollTo({ left: 0, behavior: 'smooth' });
				else if (event.key === 'End')
					viewport.scrollTo({ left: viewport.scrollWidth, behavior: 'smooth' });
				else return;
				event.preventDefault();
			};

			const resizeObserver = new ResizeObserver(scheduleThumb);
			resizeObserver.observe(viewport);
			resizeObserver.observe(track);
			viewport.addEventListener('scroll', scheduleThumb, { passive: true });
			track.addEventListener('pointerdown', onPointerDown);
			track.addEventListener('pointermove', onPointerMove);
			track.addEventListener('pointerup', onPointerUp);
			track.addEventListener('pointercancel', onPointerUp);
			track.addEventListener('keydown', onKeyDown);
			updateThumb();

			cleanup = () => {
				resizeObserver.disconnect();
				viewport.removeEventListener('scroll', scheduleThumb);
				scrolling.destroy();
				cancelAnimationFrame(thumbFrame);
				track.removeEventListener('pointerdown', onPointerDown);
				track.removeEventListener('pointermove', onPointerMove);
				track.removeEventListener('pointerup', onPointerUp);
				track.removeEventListener('pointercancel', onPointerUp);
				track.removeEventListener('keydown', onKeyDown);
			};
		});

		return {
			destroy() {
				destroyed = true;
				cleanup();
			}
		};
	};
	export let stableDiffusionResolution: '1:1' | '16:9' | '9:16' | '4:3' | '3:4' = '1:1';
	const imageResolutionOptions = [
		{ id: '1:1', shape: 'h-4 w-4' },
		{ id: '3:4', shape: 'h-[18px] w-[14px]' },
		{ id: '4:3', shape: 'h-[14px] w-[18px]' },
		{ id: '16:9', shape: 'h-3 w-5' },
		{ id: '9:16', shape: 'h-5 w-[11px]' }
	] as const;
	export let musicGenerationEnabled = false;
	export let videoGenerationEnabled = false;
	export let model3dEnabled = false;
	export let model3dQuality: Model3dQuality = 'standard';
	import { normalizeVideoGenerationModel, normalizeVideoResolution, normalizeVideoDuration, type VideoGenerationModel, type VideoResolution, type VideoDuration } from '$lib/utils/videoGeneration';
	export let videoGenerationModel: VideoGenerationModel = 'vdn_h3';
	$: if (videoGenerationModel !== normalizeVideoGenerationModel(videoGenerationModel)) {
		videoGenerationModel = normalizeVideoGenerationModel(videoGenerationModel);
	}
	export let videoGenerationResolution: VideoResolution = '352p';
	export let videoGenerationDuration: VideoDuration = '5s';
	export let videoGenerationAspectRatio: '16:9' | '9:16' = '16:9';
	const videoAspectRatioOptions = [
		{ id: '16:9', shape: 'h-3 w-5' },
		{ id: '9:16', shape: 'h-5 w-[11px]' }
	] as const;
	$: mediaAttachmentPolicy = getMediaAttachmentPolicy(
		stableDiffusionEnabled,
		stableDiffusionQuality,
		videoGenerationEnabled,
		musicGenerationEnabled,
		stableDiffusionModeOptions.mode,
		model3dEnabled
	);
	$: if (mediaAttachmentPolicy && files.length) {
		const allowed = filterMediaAttachments(mediaAttachmentPolicy, files);
		if (allowed.length !== files.length) {
			files = allowed;
			toast.warning($i18n.t('Anexos incompatíveis com o modo atual foram removidos.'));
		}
	}
	export let onNativeIntegrationChange: Function = () => {};
	export let thinkingEnabled = true;
	export let thinkingExtendedEnabled = true;
	export let thinkingUnlimitedEnabled = false;
	let reasoningLevel: ReasoningLevel = getReasoningLevel();

	let previousFileGenerationEnabled = fileGenerationEnabled;
	let previousAttachmentFingerprint = '';
	let pendingImageAttachments = 0;
	let videoPreferencesMounted = false;
	let videoPreferencesChatId: string | null = null;

	const restoreVideoPreferences = () => {
		videoGenerationModel = normalizeVideoGenerationModel(localStorage.getItem('neveai.videoModel'));
		videoGenerationResolution = normalizeVideoResolution(localStorage.getItem('neveai.videoResolution'));
		videoGenerationDuration = normalizeVideoDuration(localStorage.getItem('neveai.videoDuration'));
		videoGenerationAspectRatio =
			localStorage.getItem('neveai.videoAspectRatio') === '9:16' ? '9:16' : '16:9';
	};

	$: if (videoPreferencesMounted && videoPreferencesChatId !== $chatId) {
		videoPreferencesChatId = $chatId;
		restoreVideoPreferences();
	}

	$: {
		const attachmentFingerprint = files
			.map((file) => file?.id ?? file?.itemId ?? file?.url ?? file?.name ?? '')
			.join('|');
		const featureChanged = fileGenerationEnabled !== previousFileGenerationEnabled;
		const attachmentsChanged = attachmentFingerprint !== previousAttachmentFingerprint;

		if (featureChanged || attachmentsChanged) {
			previousFileGenerationEnabled = fileGenerationEnabled;
			previousAttachmentFingerprint = attachmentFingerprint;

			if (fileGenerationEnabled) {
				let contextChanged = false;
				files.forEach((file) => {
					const isImage = file?.type === 'image' || (file?.content_type ?? '').startsWith('image/');
					if (isImage || file?._contextManuallySet || file?._fileGenerationDefaultContext) {
						return;
					}

					file.context = 'full';
					file._fileGenerationDefaultContext = true;
					contextChanged = true;
				});
				if (contextChanged) {
					files = files;
				}
			} else if (featureChanged) {
				let contextChanged = false;
				files.forEach((file) => {
					if (!file?._fileGenerationDefaultContext) return;
					delete file.context;
					delete file._fileGenerationDefaultContext;
					contextChanged = true;
				});
				if (contextChanged) {
					files = files;
				}
			}
		}
	}


	export let messageQueue: {
		id: string;
		prompt: string;
		files: any[];
		features?: Record<string, any> | null;
	}[] = [];
	export let onQueueSendNow: (id: string) => void = () => {};
	export let onQueueEdit: (id: string) => void = () => {};
	export let onQueueDelete: (id: string) => void = () => {};

	let inputContent = null;

	let showInputVariablesModal = false;
	let inputVariablesModalCallback = (variableValues) => {};
	let inputVariables = {};
	let inputVariableValues = {};

	let showValvesModal = false;
	let selectedValvesItemId = null;

	$: onChange({
		prompt,
		files: files
			.filter((file) => file.type !== 'image')
			.map((file) => {
				return {
					...file,
					user: undefined,
					access_grants: undefined
				};
			}),
		selectedToolIds,
		webSearchEnabled,
		deepSearchEnabled,
		learningEnabled,
		fileGenerationEnabled,
		stableDiffusionEnabled,
		stableDiffusionQuality,
		stableDiffusionStyle,
		stableDiffusionResolution,
		musicGenerationEnabled,
		videoGenerationEnabled,
		model3dEnabled,
		model3dQuality,
		videoGenerationResolution,
		videoGenerationDuration,
		videoGenerationModel,
		videoGenerationAspectRatio,
		thinkingEnabled,
		thinkingExtendedEnabled
	});

	$: isCompact =
		atSelectedModel === undefined &&
		!uploadPending &&
		files.length === 0 &&
		!webSearchEnabled &&
		!deepSearchEnabled &&
		!learningEnabled &&
		!fileGenerationEnabled &&
		!stableDiffusionEnabled &&
		!musicGenerationEnabled &&
		!videoGenerationEnabled &&
		!model3dEnabled &&
		(selectedToolIds ?? []).length === 0 &&
		!isInputMultiline;

	let showTokenPopup = false;

	// Latest measured usage on the current branch, including active generation.
	$: lastUsage = getLastChatUsage(history);
	$: usageDetails = getChatUsageDetails(history, lastUsage);
	$: chatContextWindow = getChatContextWindow(history);
	$: meterModel = history?.messages?.[history.currentId]?.model || atSelectedModel?.id || selectedModels[0];
	$: meterReply = history?.messages?.[history.currentId];
	$: liveReading = meterReply?.role === 'assistant' && !meterReply.done
		? sharedTokenUsage($liveTokenUsage, meterModel, $chatId, history.currentId, chatContextWindow) : null;
	$: sharedUsage = generating || taskIds?.length || liveReading?.own ? liveReading : null;
	let displayedTotals = { own: 0, liveShared: 0 };
	const totalSampler = createTokenTotalSampler(totals => { displayedTotals = totals; });
	// A previous reply's count is only a placeholder until this reply reports usage.
	$: meterCapacity = chatContextWindow ?? sharedUsage?.capacity;
	$: meterSampleKey = JSON.stringify([$chatId, history?.currentId, meterModel, meterCapacity]);
	$: {
		const own = meterReply?.role === 'assistant' && !meterReply.done && lastUsage !== meterReply.usage ? 0 : getUsageTotalTokens(lastUsage);
		const others = sharedUsage?.others ?? 0;
		totalSampler.update(meterSampleKey, { own, liveShared: others }, responseInProgress && !meterReply?.done, meterCapacity);
	}
	$: remainingFormat = new Intl.NumberFormat($i18n.language || undefined, {
		style: 'percent', maximumFractionDigits: 0
	});
	onDestroy(() => totalSampler.destroy());

	function formatTokens(n: number): string {
		if (n >= 1_000_000) return (n / 1_000_000).toFixed(1) + 'M';
		if (n >= 1_000) return (n / 1_000).toFixed(1) + 'K';
		return String(n);
	}

	const inputVariableHandler = async (text: string): Promise<string> => {
		inputVariables = extractInputVariables(text);

		// No variables? return the original text immediately.
		if (Object.keys(inputVariables).length === 0) {
			return text;
		}
		showInputVariablesModal = true;
		return await new Promise<string>((resolve) => {
			inputVariablesModalCallback = (variableValues) => {
				inputVariableValues = { ...inputVariableValues, ...variableValues };
				replaceVariables(inputVariableValues);
				showInputVariablesModal = false;
				resolve(text);
			};
		});
	};

	const textVariableHandler = async (text: string) => {
		if (text.includes('{{CLIPBOARD}}')) {
			const clipboardText = await navigator.clipboard.readText().catch((err) => {
				toast.error($i18n.t('Failed to read clipboard contents'));
				return '{{CLIPBOARD}}';
			});

			const clipboardItems = await navigator.clipboard.read().catch((err) => {
				console.error('Failed to read clipboard items:', err);
				return [];
			});

			for (const item of clipboardItems) {
				for (const type of item.types) {
					if (type.startsWith('image/')) {
						const blob = await item.getType(type);
						const file = new File([blob], `clipboard-image.${type.split('/')[1]}`, {
							type: type
						});

						inputFilesHandler([file]);
					}
				}
			}

			text = text.replaceAll('{{CLIPBOARD}}', clipboardText.replaceAll('\r\n', '\n'));
		}

		if (text.includes('{{USER_LOCATION}}')) {
			let location;
			try {
				location = await getUserPosition();
			} catch (error) {
				toast.error($i18n.t('Location access not allowed'));
				location = 'LOCATION_UNKNOWN';
			}
			text = text.replaceAll('{{USER_LOCATION}}', String(location));
		}

		const sessionUser = await getSessionUser(localStorage.token);

		if (text.includes('{{USER_NAME}}')) {
			const name = sessionUser?.name || 'User';
			text = text.replaceAll('{{USER_NAME}}', name);
		}

		if (text.includes('{{USER_EMAIL}}')) {
			const email = sessionUser?.email || '';

			if (email) {
				text = text.replaceAll('{{USER_EMAIL}}', email);
			}
		}

		if (text.includes('{{USER_BIO}}')) {
			const bio = sessionUser?.bio || '';

			if (bio) {
				text = text.replaceAll('{{USER_BIO}}', bio);
			}
		}

		if (text.includes('{{USER_GENDER}}')) {
			const gender = sessionUser?.gender || '';

			if (gender) {
				text = text.replaceAll('{{USER_GENDER}}', gender);
			}
		}

		if (text.includes('{{USER_BIRTH_DATE}}')) {
			const birthDate = sessionUser?.date_of_birth || '';

			if (birthDate) {
				text = text.replaceAll('{{USER_BIRTH_DATE}}', birthDate);
			}
		}

		if (text.includes('{{USER_AGE}}')) {
			const birthDate = sessionUser?.date_of_birth || '';

			if (birthDate) {
				// calculate age using date
				const age = getAge(birthDate);
				text = text.replaceAll('{{USER_AGE}}', age);
			}
		}

		if (text.includes('{{USER_LANGUAGE}}')) {
			const language = localStorage.getItem('locale') || 'en-US';
			text = text.replaceAll('{{USER_LANGUAGE}}', language);
		}

		if (text.includes('{{CURRENT_DATE}}')) {
			const date = getFormattedDate();
			text = text.replaceAll('{{CURRENT_DATE}}', date);
		}

		if (text.includes('{{CURRENT_TIME}}')) {
			const time = getFormattedTime();
			text = text.replaceAll('{{CURRENT_TIME}}', time);
		}

		if (text.includes('{{CURRENT_DATETIME}}')) {
			const dateTime = getCurrentDateTime();
			text = text.replaceAll('{{CURRENT_DATETIME}}', dateTime);
		}

		if (text.includes('{{CURRENT_TIMEZONE}}')) {
			const timezone = getUserTimezone();
			text = text.replaceAll('{{CURRENT_TIMEZONE}}', timezone);
		}

		if (text.includes('{{CURRENT_WEEKDAY}}')) {
			const weekday = getWeekday();
			text = text.replaceAll('{{CURRENT_WEEKDAY}}', weekday);
		}

		return text;
	};

	const replaceVariables = (variables: Record<string, any>) => {
		console.log('Replacing variables:', variables);

		const chatInput = document.getElementById('chat-input');

		if (chatInput) {
			chatInputElement.replaceVariables(variables);
			chatInputElement.focus();
		}
	};

	export const setText = async (text?: string, cb?: (text: string) => void) => {
		const chatInput = document.getElementById('chat-input');

		if (chatInput) {
			if (text !== '') {
				text = await textVariableHandler(text || '');
			}

			chatInputElement?.setText(text);
			chatInputElement?.focus();

			if (text !== '') {
				text = await inputVariableHandler(text);
			}

			await tick();
			if (cb) await cb(text);
		}
	};

	const getCommand = () => {
		const chatInput = document.getElementById('chat-input');
		let word = '';

		if (chatInput) {
			word = chatInputElement?.getWordAtDocPos();
		}

		return word;
	};

	const replaceCommandWithText = (text) => {
		const chatInput = document.getElementById('chat-input');
		if (!chatInput) return;

		chatInputElement?.replaceCommandWithText(text);
	};

	const insertTextAtCursor = async (text: string) => {
		const chatInput = document.getElementById('chat-input');
		if (!chatInput) return;

		text = await textVariableHandler(text);

		if (command) {
			replaceCommandWithText(text);
		} else {
			chatInputElement?.insertContent(text);
		}

		await tick();
		text = await inputVariableHandler(text);
		await tick();

		const chatInputContainer = document.getElementById('chat-input-container');
		if (chatInputContainer) {
			chatInputContainer.scrollTop = chatInputContainer.scrollHeight;
		}

		await tick();
		if (chatInput) {
			chatInput.focus();
			chatInput.dispatchEvent(new Event('input'));

			const words = extractCurlyBraceWords(prompt);

			if (words.length > 0) {
				const word = words.at(0);
				await tick();
			} else {
				chatInput.scrollTop = chatInput.scrollHeight;
			}
		}
	};

	let command = '';
	export let showCommands = false;
	$: showCommands = ['#', '@', '$'].includes(command?.charAt(0)) || '\\#' === command?.slice(0, 2);
	let suggestions = null;

	let showTools = false;

	let loaded = false;
	let showThinkingDropdown = false;
	let showImageQualityDropdown = false;
	let showMeshQualityDropdown = false;
	$: if (!model3dEnabled) showMeshQualityDropdown = false;
	let showImageModeDropdown = false;
	
	
	let showImageResolutionDropdown = false;
	let dropdownChatId = $chatId;
	$: if (['qwen_image_2s', 'qwen_image_2_1_official'].includes(stableDiffusionQuality) && hasImageAttachment)
		showImageResolutionDropdown = false;
	let showVideoResolutionDropdown = false;
	let showVideoModeDropdown = false;
	let videoModeButton: HTMLButtonElement;
	let videoModeMenu: HTMLElement;
	$: if ($mobile) showVideoResolutionDropdown = false;
	let showVideoAspectRatioDropdown = false;
	
	const closeComposerDropdowns = () => {
		showMeshQualityDropdown = false;
		showImageModeDropdown = false;
		showThinkingDropdown = false;
		showImageQualityDropdown = false;
		showImageResolutionDropdown = false;
		showVideoResolutionDropdown = false;
		showVideoAspectRatioDropdown = false;
		showVideoModeDropdown = false;
	};
	onMount(() => onChatDropdownDismiss(() => {
		closeComposerDropdowns();
		showTokenPopup = false;
	}));
	$: if (!videoGenerationEnabled) {
		showVideoResolutionDropdown = false;
		showVideoAspectRatioDropdown = false;
		showVideoModeDropdown = false;
	}
	$: if (videoGenerationEnabled && hasImageAttachment) showVideoAspectRatioDropdown = false;
	$: if (stableDiffusionEnabled || videoGenerationEnabled) {
		showThinkingDropdown = false;
	}

	
	$: if (!stableDiffusionEnabled) {
		showImageModeDropdown = false;
		showImageQualityDropdown = false;
		showImageResolutionDropdown = false;
	}
	$: if (stableDiffusionQuality !== 'qwen_image_2s') showImageModeDropdown = false;
	function clearImageModeSource() {
		stableDiffusionModeOptions = { ...stableDiffusionModeOptions, source_id: undefined, mask: null, crop: null, reference_crops: [] };
	}
	$: if (stableDiffusionModeOptions.source_id && imageModeSourceKey(imageModeFiles(files)[0]) !== stableDiffusionModeOptions.source_id) clearImageModeSource();
	
	$: if (dropdownChatId !== $chatId) {
		dropdownChatId = $chatId;
		videoEditAttachment = undefined;
		showThinkingDropdown = false;
		showImageModeDropdown = false;
		showImageQualityDropdown = false;
		showImageResolutionDropdown = false;
		showVideoResolutionDropdown = false;
		showVideoAspectRatioDropdown = false;
		showVideoModeDropdown = false;
	}

	const isImageResolution = (value: string | null): value is typeof stableDiffusionResolution =>
		['1:1', '16:9', '9:16', '4:3', '3:4'].includes(value ?? '');
	const imageResolutionStorageKey = (quality: typeof stableDiffusionQuality) => {
		if (quality === 'qwen_image_2s') return 'neveai.imageResolution.neve_image_2';
		if (quality === 'qwen_image_2_1_official') return 'neveai.imageResolution.neve_image_2_1';
		return null;
	};
	const saveImageResolution = (quality: typeof stableDiffusionQuality) => {
		const storageKey = imageResolutionStorageKey(quality);
		if (storageKey) localStorage.setItem(storageKey, stableDiffusionResolution);
	};
	const restoreImageResolution = (quality: typeof stableDiffusionQuality) => {
		const storageKey = imageResolutionStorageKey(quality);
		if (!storageKey) return '1:1';
		const savedResolution = localStorage.getItem(storageKey);
		return isImageResolution(savedResolution) ? savedResolution : '1:1';
	};
	const selectImageModel = (
		quality: typeof stableDiffusionQuality
	) => {
		saveImageResolution(stableDiffusionQuality);
		stableDiffusionQuality = quality;
		stableDiffusionResolution = restoreImageResolution(stableDiffusionQuality);
		localStorage.setItem('neveai.imageQuality', stableDiffusionQuality);
		showImageQualityDropdown = false;
	};

	const selectImageResolution = (resolution: typeof stableDiffusionResolution) => {
		stableDiffusionResolution = resolution;
		saveImageResolution(stableDiffusionQuality);
		showImageResolutionDropdown = false;
	};
	let appliedThinkingModeKey = '';
	const applyReasoningLevel = (level: ReasoningLevel) => {
		reasoningLevel = $mobile && level > 0 ? 1 : level;
		const state = getReasoningState(reasoningLevel);
		thinkingEnabled = state.enabled;
		thinkingExtendedEnabled = state.extended;
		thinkingUnlimitedEnabled = state.unlimited;
	};
	const changeReasoningLevel = (level: ReasoningLevel) => {
		setReasoningLevel(level);
		applyReasoningLevel(level);
	};
	// Mobile exposes only Medium/off; retain the saved desktop level on resize.
	$: applyReasoningLevel($mobile ? Math.min(getReasoningLevel(), 1) as ReasoningLevel : getReasoningLevel());

	let isComposing = false;
	// Safari has a bug where compositionend is not triggered correctly #16615
	// when using the virtual keyboard on iOS.
	let compositionEndedAt = -2e8;
	const isSafari = /^((?!chrome|android).)*safari/i.test(navigator.userAgent);
	function inOrNearComposition(event: Event) {
		if (isComposing) {
			return true;
		}
		// See https://www.stum.de/2016/06/24/handling-ime-events-in-javascript/.
		// On Japanese input method editors (IMEs), the Enter key is used to confirm character
		// selection. On Safari, when Enter is pressed, compositionend and keydown events are
		// emitted. The keydown event triggers newline insertion, which we don't want.
		// This method returns true if the keydown event should be ignored.
		// We only ignore it once, as pressing Enter a second time *should* insert a newline.
		// Furthermore, the keydown event timestamp must be close to the compositionEndedAt timestamp.
		// This guards against the case where compositionend is triggered without the keyboard
		// (e.g. character confirmation may be done with the mouse), and keydown is triggered
		// afterwards- we wouldn't want to ignore the keydown event in this case.
		if (isSafari && Math.abs(event.timeStamp - compositionEndedAt) < 500) {
			compositionEndedAt = -2e8;
			return true;
		}
		return false;
	}

	let chatInputElement;

	const inlineDisplayOwners = new Map<string, () => void>();
	$: for (const [source, release] of inlineDisplayOwners) {
		if (!files.some(file => file.url === source)) {
			inlineDisplayOwners.delete(source);
			release();
		}
	}
	onDestroy(() => { for (const release of inlineDisplayOwners.values()) release(); });
	let filesInputElement: HTMLInputElement;

	let inputFiles;

	let showInputModal = false;

	export let dragged = false;
	let chatDragged = false;
	let shiftKey = false;
	let isInputMultiline = false;
	let composerContentRevision = 0;
	let chatInputContainerEl: HTMLElement | null = null;

	function expandWrappedInput(node: HTMLElement | null = chatInputContainerEl) {
		const paragraph = node?.querySelector('.ProseMirror p');
		if (!paragraph?.textContent) return;
		const style = getComputedStyle(paragraph);
		const lineHeight = parseFloat(style.lineHeight);
		const effectiveLineHeight = Number.isNaN(lineHeight) ? parseFloat(style.fontSize) * 1.5 : lineHeight;
		if (paragraph.getBoundingClientRect().height > effectiveLineHeight + 4) {
			isInputMultiline = true;
		}
	}

	function compactInputSize(node: HTMLElement, compact: boolean) {
		let enabled = compact;
		const observer = new ResizeObserver(() => {
			if (!enabled) return;
			expandWrappedInput(node);
			// Expand before paint, then stop observing before the layout changes.
			if (isInputMultiline) observer.disconnect();
		});
		if (enabled) observer.observe(node);
		return {
			update(value: boolean) {
				enabled = value;
				if (enabled) observer.observe(node);
				else observer.disconnect();
			},
			destroy() {
				observer.disconnect();
			}
		};
	}
	$: activeChipTextClass = $showArtifacts ? 'hidden @sm:inline' : 'inline';

	type ViewportDropdownOptions =
		| boolean
		| {
				fullWidth?: boolean;
				positionAnchorId?: string;
				fitAvailableHeight?: boolean;
				immediate?: boolean;
				tokenUsage?: boolean;
		  };

	function viewportDropdown(node: HTMLElement, options: ViewportDropdownOptions = false) {
		const fullWidth = typeof options === 'boolean' ? options : (options.fullWidth ?? false);
		const fitAvailableHeight =
			typeof options === 'object' && (options.fitAvailableHeight ?? false);
		const widthAnchor = fullWidth ? node.closest<HTMLElement>('#message-input-container') : null;
		const positionAnchor =
			typeof options === 'object' && options.positionAnchorId
				? document.getElementById(options.positionAnchorId)
				: fullWidth
					? widthAnchor
					: node.parentElement;
		if (!positionAnchor || (fullWidth && !widthAnchor)) return;

		const anchorId = positionAnchor.id || 'message-input-container';
		node.dataset.composerDropdownAnchor = anchorId;
		if (fitAvailableHeight) {
			const opensAbove = Boolean(history?.currentId);
			node.dataset.dropdownSide = opensAbove ? 'top' : 'bottom';
			node.style.setProperty('--image-style-dropdown-enter-y', opensAbove ? '6px' : '-6px');
		}
		if (node.id) {
			document.querySelectorAll<HTMLElement>(`#${CSS.escape(node.id)}`).forEach((panel) => {
				if (panel !== node && panel.parentElement === document.body) panel.remove();
			});
		}
		if (fullWidth && widthAnchor)
			node.style.width = `${widthAnchor.getBoundingClientRect().width}px`;
		document.body.appendChild(node);
		node.style.position = 'fixed';
		node.style.top = '0';
		node.style.left = '0';
		node.style.bottom = 'auto';
		node.style.margin = '0';
		node.style.maxWidth = 'calc(100vw - 16px)';
		node.style.maxHeight = 'calc(100dvh - 16px)';
		node.style.overflowY = 'auto';
		let active = true;

		if (fitAvailableHeight && widthAnchor) {
			let animationFrame: number | null = null;
			const visualViewport = window.visualViewport;
			node.style.overflowX = 'hidden';
			node.style.overscrollBehavior = 'contain';

			const setStyle = (property: string, value: string) => {
				if (node.style.getPropertyValue(property) !== value) {
					node.style.setProperty(property, value);
				}
			};

			const positionWithinViewport = () => {
				animationFrame = null;
				if (!active) return;

				const viewportLeft = visualViewport?.offsetLeft ?? 0;
				const viewportTop = visualViewport?.offsetTop ?? 0;
				const viewportWidth = visualViewport?.width ?? window.innerWidth;
				const viewportHeight = visualViewport?.height ?? window.innerHeight;
				const viewportRight = viewportLeft + viewportWidth;
				const viewportBottom = viewportTop + viewportHeight;
				const viewportPadding = 8;
				const dropdownGap = 6;
				const widthRect = widthAnchor.getBoundingClientRect();
				const anchorRect = positionAnchor.getBoundingClientRect();
				const availableAbove = Math.max(
					0,
					Math.floor(anchorRect.top - dropdownGap - (viewportTop + viewportPadding))
				);
				const availableBelow = Math.max(
					0,
					Math.floor(viewportBottom - viewportPadding - dropdownGap - anchorRect.bottom)
				);
				const prefersAbove = Boolean(history?.currentId);
				const preferredHeight = prefersAbove ? availableAbove : availableBelow;
				const alternateHeight = prefersAbove ? availableBelow : availableAbove;
				const opensAbove =
					preferredHeight < 120 && alternateHeight > preferredHeight ? !prefersAbove : prefersAbove;
				const availableHeight = opensAbove ? availableAbove : availableBelow;
				const availableWidth = Math.max(0, viewportWidth - viewportPadding * 2);
				const width = Math.min(widthRect.width, availableWidth);

				setStyle('width', `${width}px`);
				setStyle('maxHeight', `${availableHeight}px`);

				// Measure only after applying the current viewport constraints.
				const panelHeight = node.getBoundingClientRect().height;
				const left = Math.min(
					Math.max(widthRect.left, viewportLeft + viewportPadding),
					Math.max(viewportLeft + viewportPadding, viewportRight - viewportPadding - width)
				);
				const top = opensAbove
					? Math.max(viewportTop + viewportPadding, anchorRect.top - dropdownGap - panelHeight)
					: Math.min(
							anchorRect.bottom + dropdownGap,
							viewportBottom - viewportPadding - panelHeight
						);

				setStyle('left', `${Math.round(left)}px`);
				setStyle('top', `${Math.round(top)}px`);
				node.dataset.dropdownSide = opensAbove ? 'top' : 'bottom';
				node.style.setProperty('--image-style-dropdown-enter-y', opensAbove ? '6px' : '-6px');
			};

			const schedulePositionUpdate = () => {
				if (!active || animationFrame !== null) return;
				animationFrame = window.requestAnimationFrame(positionWithinViewport);
			};

			const cleanup = autoUpdate(positionAnchor, node, schedulePositionUpdate);
			visualViewport?.addEventListener('resize', schedulePositionUpdate);
			visualViewport?.addEventListener('scroll', schedulePositionUpdate);
			if (typeof options === 'object' && options.immediate) {
				if (animationFrame !== null) cancelAnimationFrame(animationFrame);
				positionWithinViewport();
			} else schedulePositionUpdate();

			return {
				destroy() {
					active = false;
					cleanup();
					visualViewport?.removeEventListener('resize', schedulePositionUpdate);
					visualViewport?.removeEventListener('scroll', schedulePositionUpdate);
					if (animationFrame !== null) window.cancelAnimationFrame(animationFrame);
					node.remove();
				}
			};
		}

		let updateRevision = 0;
		const update = async () => {
			if (!active) return;
			const revision = ++updateRevision;
			if (fullWidth && widthAnchor)
				node.style.width = `${widthAnchor.getBoundingClientRect().width}px`;
			const tokenUsage = typeof options === 'object' && options.tokenUsage;
			const alignEnd = anchorId === 'thinking-dropdown-container' || (tokenUsage && ($mobile || $showArtifacts));
			const middleware = [offset(tokenUsage ? 10 : 6), flip(), shift({ padding: 8, crossAxis: anchorId === 'thinking-dropdown-container' })];
			const { x, y } = await computePosition(positionAnchor, node, {
				strategy: 'fixed',
				placement: tokenUsage
					? (alignEnd ? 'top-end' : 'top')
					: `${history?.currentId ? 'top' : 'bottom'}-${alignEnd ? 'end' : 'start'}`,
				middleware
			});
			if (!active || revision !== updateRevision) return;
			const left = fullWidth && widthAnchor ? widthAnchor.getBoundingClientRect().left : x;
			Object.assign(node.style, { left: `${left}px`, top: `${y}px` });
		};
		const cleanup = autoUpdate(positionAnchor, node, update);
		return {
			destroy() {
				active = false;
				cleanup();
				node.remove();
			}
		};
	}

	let user = null;
	export let placeholder = '';

	let visionCapableModels = [];
	$: visionCapableModels = (atSelectedModel?.id ? [atSelectedModel.id] : selectedModels).filter(
		(model) => $models.find((m) => m.id === model)?.info?.meta?.capabilities?.vision ?? true
	);

	let fileUploadCapableModels = [];
	$: fileUploadCapableModels = (atSelectedModel?.id ? [atSelectedModel.id] : selectedModels).filter(
		(model) => $models.find((m) => m.id === model)?.info?.meta?.capabilities?.file_upload ?? true
	);

	let webSearchCapableModels = [];
	$: webSearchCapableModels = (atSelectedModel?.id ? [atSelectedModel.id] : selectedModels).filter(
		(model) => $models.find((m) => m.id === model)?.info?.meta?.capabilities?.web_search ?? true
	);

	let showToolsButton = false;
	$: showToolsButton = ($tools ?? []).length > 0 || ($toolServers ?? []).length > 0;

	let showWebSearchButton = false;
	$: showWebSearchButton = $_user.role === 'admin' || $_user?.permissions?.features?.web_search;

	$: showLearningButton = $_user.role === 'admin' || ($_user?.permissions?.features?.guided_learning ?? true);

	let showFileGenerationButton = true;

	let showStableDiffusionButton = false;
	$: showStableDiffusionButton =
		$config?.features?.enable_stable_diffusion &&
		($_user.role === 'admin' || $_user?.permissions?.features?.stable_diffusion);

	let showMusicGenerationButton = false;
	$: showMusicGenerationButton =
		$config?.features?.enable_music_generation &&
		($_user.role === 'admin' || $_user?.permissions?.features?.music_generation);

	let showVideoGenerationButton = false;
	$: showVideoGenerationButton =
		$config?.features?.enable_video_generation &&
		($_user.role === 'admin' || $_user?.permissions?.features?.video_generation);

	let showThinkingButton = false;
	let thinkingModeModelKey = '';
	$: showThinkingButton = selectedModels.length > 0;
	$: showReasoningControl = showThinkingButton && !stableDiffusionEnabled && !videoGenerationEnabled && !model3dEnabled;
	$: if (!showReasoningControl) showThinkingDropdown = false;
	$: thinkingModeModelKey = showThinkingButton ? selectedModels.join('\u0000') : '';
	$: if (showThinkingButton && thinkingModeModelKey !== appliedThinkingModeKey) {
		applyReasoningLevel(getReasoningLevel());
		appliedThinkingModeKey = thinkingModeModelKey;
	}
	$: if (!showThinkingButton) {
		thinkingEnabled = true;
		thinkingExtendedEnabled = true;
		thinkingUnlimitedEnabled = false;
		appliedThinkingModeKey = '';
	}

	const scrollToBottom = () => {
		const element = document.getElementById('messages-container');
		element.scrollTo({
			top: element.scrollHeight,
			behavior: 'smooth'
		});
	};

	const screenCaptureHandler = async () => {
		try {
			// Request screen media
			const mediaStream = await navigator.mediaDevices.getDisplayMedia({
				video: true,
				audio: false
			});
			// Once the user selects a screen, temporarily create a video element
			const video = document.createElement('video');
			video.srcObject = mediaStream;
			// Ensure the video loads without affecting user experience or tab switching
			await video.play();
			// Set up the canvas to match the video dimensions
			const canvas = document.createElement('canvas');
			canvas.width = video.videoWidth;
			canvas.height = video.videoHeight;
			// Grab a single frame from the video stream using the canvas
			const context = canvas.getContext('2d');
			context.drawImage(video, 0, 0, canvas.width, canvas.height);
			// Stop all video tracks (stop screen sharing) after capturing the image
			mediaStream.getTracks().forEach((track) => track.stop());

			// bring back focus to this current tab, so that the user can see the screen capture
			window.focus();

			// Convert the canvas to a Base64 image URL
			const imageUrl = canvas.toDataURL('image/png');
			const blob = await (await fetch(imageUrl)).blob();
			const file = new File([blob], `screen-capture-${Date.now()}.png`, { type: 'image/png' });
			inputFilesHandler([file]);
			// Clean memory: Clear video srcObject
			video.srcObject = null;
		} catch (error) {
			// Handle any errors (e.g., user cancels screen sharing)
			console.error('Error capturing screen:', error);
		}
	};

	let processingDocuments = 0;
	const documentQueue: Array<() => void> = [];
	async function processDocument<T>(process: () => Promise<T>): Promise<T> {
		if (processingDocuments >= 2) await new Promise<void>(resolve => documentQueue.push(resolve));
		else processingDocuments++;
		try {
			return await process();
		} finally {
			const next = documentQueue.shift();
			if (next) next();
			else processingDocuments--;
		}
	}

	const uploadFileHandler = async (file, process = true, itemData = {}) => {
		if ($_user?.role !== 'admin' && !($_user?.permissions?.chat?.file_upload ?? true)) {
			toast.error($i18n.t('Este recurso não suporta anexos.'));
			return null;
		}
		const policy = mediaAttachmentPolicy ?? getMediaAttachmentPolicy(
			stableDiffusionEnabled,
			stableDiffusionQuality,
			videoGenerationEnabled,
			musicGenerationEnabled,
			activeImageMode
		);
		if (policy?.maxCount === 0) {
			toast.error($i18n.t('Este modelo não aceita anexos.'));
			return null;
		}
		if (policy && !isMediaAttachmentAllowed(policy, file)) {
			toast.error($i18n.t('Este formato de anexo não é permitido neste modo.'));
			return null;
		}
		if (policy && files.length + pendingImageAttachments >= policy.maxCount) {
			toast.error(
				policy.maxCount === 1
					? $i18n.t('Este modo aceita até 1 imagem.')
					: $i18n.t('Este modo aceita até {{count}} imagens.', { count: policy.maxCount })
			);
			return null;
		}

		const isImageFile = file?.type?.startsWith('image/') ?? false;
		if (
			!policy &&
			(!isImageFile || (!stableDiffusionEnabled && !videoGenerationEnabled && !model3dEnabled)) &&
			fileUploadCapableModels.length !== selectedModels.length
		) {
			toast.error($i18n.t('Model(s) do not support file upload'));
			return null;
		}

		const tempItemId = uuidv4();
		const fileItem: any = {
			type: 'file',
			file: '',
			id: null,
			url: '',
			name: file.name,
			collection_name: '',
			status: 'uploading',
			size: file.size,
			content_type: file.type,
			error: '',
			itemId: tempItemId,
			...itemData
		};

		if (fileItem.size == 0) {
			toast.error($i18n.t('You cannot upload an empty file.'));
			return null;
		}

		files = [...files, fileItem];

		if (!$temporaryChatEnabled) {
			try {
				// If the file is an audio file, provide the language for STT.
				let metadata = null;
				if (
					(file.type.startsWith('audio/') || file.type.startsWith('video/')) &&
					$settings?.audio?.stt?.language
				) {
					metadata = {
						language: $settings?.audio?.stt?.language
					};
				}

				// During the file upload, file content is automatically extracted.
				const send = () => uploadFile(localStorage.token, file, metadata, process);
				const uploadedFile = process ? await processDocument(send) : await send();

				if (uploadedFile) {
					console.log('File upload completed:', {
						id: uploadedFile.id,
						name: fileItem.name,
						collection: uploadedFile?.meta?.collection_name
					});

					if (uploadedFile.error) {
						throw new Error(file.name + ': ' + uploadedFile.error);
					}

					fileItem.status = 'uploaded';
					fileItem.file = uploadedFile;
					fileItem.id = uploadedFile.id;
					fileItem.collection_name =
						uploadedFile?.meta?.collection_name || uploadedFile?.collection_name;
					fileItem.content_type = uploadedFile.meta?.content_type || uploadedFile.content_type;
					fileItem.url = `${uploadedFile.id}`;

					files = files;
				} else {
					files = files.filter((item) => item?.itemId !== tempItemId);
				}
			} catch (e) {
				toast.error(`${e}`);
				files = files.filter((item) => item?.itemId !== tempItemId);
			}
		} else {
			// If temporary chat is enabled, we just add the file to the list without uploading it.

			const content = await processDocument(() => extractContentFromFile(file)).catch((error) => {
				toast.error(
					$i18n.t('Failed to extract content from the file: {{error}}', { error: error })
				);
				return null;
			});

			if (content === null) {
				toast.error($i18n.t('Failed to extract content from the file.'));
				files = files.filter((item) => item?.itemId !== tempItemId);
				return null;
			} else {
				console.log('Extracted content from file:', {
					name: file.name,
					size: file.size,
					content: content
				});

				fileItem.status = 'uploaded';
				fileItem.type = 'text';
				fileItem.content = content;
				fileItem.id = uuidv4(); // Temporary ID for the file

				files = files;
			}
		}
	};

	const inputFilesHandler = (inputFiles) => model3dEnabled && meshSlots
		? meshSlots.append(Array.from(inputFiles)) : processInputFiles(inputFiles);
	const processInputFiles = async (inputFiles) => {
		if (videoEditActive) {
			await importVideoEditAttachment(Array.from(inputFiles));
			return;
		}
		console.log('Input files handler called with:', inputFiles);

		if (
			($config?.file?.max_count ?? null) !== null &&
			files.length + inputFiles.length > $config?.file?.max_count
		) {
			toast.error(
				$i18n.t(`You can only chat with a maximum of {{maxCount}} file(s) at a time.`, {
					maxCount: $config?.file?.max_count
				})
			);
			return;
		}
		const policy = mediaAttachmentPolicy ?? getMediaAttachmentPolicy(
			stableDiffusionEnabled,
			stableDiffusionQuality,
			videoGenerationEnabled,
			musicGenerationEnabled,
			activeImageMode
		);
		const acceptedFiles = [];
		let remainingSlots = policy
			? policy.maxCount - files.length - pendingImageAttachments
			: Infinity;
		for (const file of inputFiles) {
			if (policy?.maxCount === 0) {
				toast.error($i18n.t('Este modelo não aceita anexos.'));
				break;
			}
			if (policy && !isMediaAttachmentAllowed(policy, file)) {
				toast.error($i18n.t('Este formato de anexo não é permitido neste modo.'));
				continue;
			}
			if (remainingSlots <= 0) {
				toast.error(
					policy.maxCount === 1
						? $i18n.t('Este modo aceita até 1 imagem.')
						: $i18n.t('Este modo aceita até {{count}} imagens.', { count: policy.maxCount })
				);
				break;
			}
			if (
				policy &&
				($config?.file?.max_size ?? null) !== null &&
				file.size > $config.file.max_size * 1024 * 1024
			) {
				toast.error(
					$i18n.t('File size should not exceed {{maxSize}} MB.', { maxSize: $config.file.max_size })
				);
				continue;
			}
			acceptedFiles.push(file);
			if (policy) remainingSlots--;
			if (policy && file.type.startsWith('image/')) pendingImageAttachments++;
		}

		const processInputFile = async (file) => {
			console.log('Processing file:', {
				name: file.name,
				type: file.type,
				size: file.size,
				extension: file.name.split('.').at(-1)
			});

			if (
				($config?.file?.max_size ?? null) !== null &&
				file.size > ($config?.file?.max_size ?? 0) * 1024 * 1024
			) {
				console.log('File exceeds max size limit:', {
					fileSize: file.size,
					maxSize: ($config?.file?.max_size ?? 0) * 1024 * 1024
				});
				toast.error(
					$i18n.t(`File size should not exceed {{maxSize}} MB.`, {
						maxSize: $config?.file?.max_size
					})
				);
				return;
			}

			if (file['type'].startsWith('image/')) {
				let reserved = Boolean(policy);
				const releaseReservation = () => {
					if (reserved) pendingImageAttachments = Math.max(0, pendingImageAttachments - 1);
					reserved = false;
				};
				if (
					visionCapableModels.length === 0 &&
					!stableDiffusionEnabled &&
					!videoGenerationEnabled &&
					!model3dEnabled
				) {
					releaseReservation();
					toast.error($i18n.t('Selected model(s) do not support image inputs'));
					return;
				}

				const { width, height } = imageCompressionBounds($settings, $config);
				try {
					let readableFile = file.type === 'image/heic' ? await convertHeicToJpeg(file) : file;
					const prepared = readableFile instanceof File;
					if (prepared) readableFile = await prepareImageUpload(readableFile, width, height);
					// Only temporary chats need a Base64 representation of the image.
					if (!$temporaryChatEnabled && prepared) {
						releaseReservation();
						await uploadFileHandler(readableFile, false);
						return;
					}
					let imageUrl = await new Promise<string>((resolve, reject) => {
						const reader = new FileReader();
						reader.onload = (event) => resolve(String(event.target?.result ?? ''));
						reader.onerror = () => reject(reader.error);
						reader.readAsDataURL(readableFile);
					});
					if (!prepared && (width || height)) imageUrl = String(await compressImage(imageUrl, width, height, readableFile.type));
					if ($temporaryChatEnabled) {
						releaseReservation();
						const activePolicy = mediaAttachmentPolicy ?? getMediaAttachmentPolicy(
							stableDiffusionEnabled,
							stableDiffusionQuality,
							videoGenerationEnabled,
							musicGenerationEnabled,
							activeImageMode
						);
						if (
							activePolicy &&
							(!isMediaAttachmentAllowed(activePolicy, file) ||
								files.length + pendingImageAttachments >= activePolicy.maxCount)
						)
							return;
						if (prepared && !inlineDisplayOwners.has(imageUrl)) {
							const display = registerInlineImageDisplay(imageUrl, readableFile);
							if (display) inlineDisplayOwners.set(imageUrl, display.release);
						}
						files = [...files, { type: 'image', url: imageUrl }];
					} else {
						const blob = await (await fetch(imageUrl)).blob();
						const compressedFile = new File([blob], file.name, { type: file.type });
						releaseReservation();
						await uploadFileHandler(compressedFile, false);
					}
				} catch (error) {
					toast.error(String(error));
				} finally {
					releaseReservation();
				}
			} else {
				await uploadFileHandler(file);
			}
		};
		if (policy?.kind === 'image') {
			for (const file of acceptedFiles) await processInputFile(file);
		} else {
			acceptedFiles.forEach((file) => {
				void processInputFile(file);
			});
		}
	};

	const handleChatInputPaste = async (eventDetail: CustomEvent<{ event: ClipboardEvent }>) => {
		const event: ClipboardEvent = eventDetail.detail.event;
		const clipboardData = event.clipboardData;
		const pastedText = clipboardData?.getData('text/plain') ?? '';

		if (
			!shiftKey &&
			!stableDiffusionEnabled &&
			!musicGenerationEnabled &&
			!videoGenerationEnabled &&
			!model3dEnabled &&
			pastedText.length > PASTED_TEXT_CHARACTER_LIMIT
		) {
			event.preventDefault();
			const pastedTextLineCount = pastedText.split(/\r\n|\r|\n/).length;
			const file = new File([new Blob([pastedText], { type: 'text/plain' })], 'Texto colado.txt', {
				type: 'text/plain'
			});
			await uploadFileHandler(file, true, {
				name: 'Texto colado',
				pastedText: true,
				pastedTextTitle: pastedText.replace(/\s+/g, ' ').trim().slice(0, 100),
				...(pastedTextLineCount <= PASTED_TEXT_FULL_CONTEXT_LINE_LIMIT ? { context: 'full' } : {})
			});
			return;
		}

		for (const item of Array.from(clipboardData?.items ?? [])) {
			if (item.type === 'text/plain') continue;
			const file = item.getAsFile();
			if (file) {
				event.preventDefault();
				await inputFilesHandler([file]);
			}
		}
	};

	// An image-only prompt has no editable focus target after picking its reference.
	const focusImageComposer = async (surface: HTMLElement) => {
		await tick();
		const active = document.activeElement;
		if (surface.isConnected && imagePromptHidden && active?.closest('[data-image-slot]') && surface.contains(active)) {
			surface.focus({preventScroll: true});
		}
	};
	$: if (composerSurface && imagePromptHidden && canSubmitMessage && !uploadPending && !pendingImageAttachments)
		void focusImageComposer(composerSurface);

	const imageComposerEnter = (event: KeyboardEvent) => {
		if (dictation || event.key !== 'Enter' || !imagePromptHidden || !composerSurface?.getClientRects().length ||
			event.defaultPrevented || event.repeat || event.isComposing || event.keyCode === 229 ||
			event.shiftKey || event.altKey || (($settings?.ctrlEnterToSend ?? false) && !(event.ctrlKey || event.metaKey)) ||
			responseInProgress || sendDisabled || !canSubmitMessage || uploadPending || pendingImageAttachments) return;
		const target = event.target;
		if (!(target instanceof HTMLElement) || (target !== document.body && target !== document.documentElement &&
			(!composerSurface.contains(target) || target.closest('button,a,input,select,textarea,[contenteditable=true],[role=button]')))) return;
		if (showImageModeEditor || Array.from(document.querySelectorAll('[role=dialog]:not([aria-hidden=true]),[role=menu][data-state=open]')).some(el => el.getClientRects().length)) return;
		event.preventDefault();
		submitComposer();
	};

	const pasteImageOverComposer = (event: ClipboardEvent) => {
		if (dictation || event.defaultPrevented || (!model3dEnabled && activeImageMode === 'normal') ||
			(!composerSurface?.matches(':hover') && !(model3dEnabled && composerSurface?.contains(document.activeElement))) ||
			(responseInProgress && !model3dEnabled) || uploadPending || (model3dEnabled && attachmentsPending)) return;
		if (event.target instanceof Element &&
			event.target.closest('input, textarea, [contenteditable]:not([contenteditable="false"]), [role="dialog"]')) return;
		if (document.querySelector('[role="dialog"][aria-modal="true"]:not([aria-hidden="true"])')) return;
		const images = Array.from(event.clipboardData?.files ?? []).filter((file) => file.type.startsWith('image/'));
		if (!images.length) return;
		event.preventDefault();
		void inputFilesHandler(images);
	};

	const onDragOver = (e: DragEvent) => {
		e.preventDefault();
		if (showVideoEditor || (e.target instanceof Element && e.target.closest('[data-model3d-views]'))) {
			dragged = false;
			return;
		}

		// Check if a file is being dragged.
		if (e.dataTransfer?.types?.includes('Files')) {
			dragged = true;
		} else {
			dragged = false;
		}
	};

	const onDragLeave = (e: DragEvent) => {
		if ((e.currentTarget as HTMLElement)?.contains(e.relatedTarget as Node)) {
			return;
		}
		dragged = false;
	};

	const onDrop = async (e: DragEvent) => {
		e.preventDefault();
		console.log(e);

		if (e.dataTransfer?.files) {
			const inputFiles = Array.from(e.dataTransfer?.files);
			if (inputFiles && inputFiles.length > 0) {
				console.log(inputFiles);
				inputFilesHandler(inputFiles);
			}
		}

		dragged = false;
	};

	// --- Chat drag-and-drop onto the input bar ---
	const pendingChatAttachments = new Set<string>();
	const onInputDragOver = (e: DragEvent) => {
		const transfer = e.dataTransfer;
		chatDragged = !videoEditActive && !!transfer?.types.includes('application/x-neve-chat');
		if (transfer?.types.includes('application/x-neve-folder') || (videoEditActive && transfer?.types.includes('application/x-neve-chat'))) {
			e.preventDefault();
			e.stopPropagation();
			transfer.dropEffect = 'none';
		} else if (chatDragged) {
			e.preventDefault();
		}
	};

	const onInputDragLeave = (e: DragEvent) => {
		if ((e.currentTarget as HTMLElement)?.contains(e.relatedTarget as Node)) {
			return;
		}
		chatDragged = false;
	};

	const onInputDrop = async (e: DragEvent) => {
		chatDragged = false;
		if (e.dataTransfer?.types.includes('application/x-neve-folder') || (videoEditActive && e.dataTransfer?.types.includes('application/x-neve-chat'))) {
			e.preventDefault();
			e.stopPropagation();
			return;
		}
		if (videoEditActive && e.dataTransfer?.files.length) {
			e.preventDefault();
			e.stopPropagation();
			dragged = false;
			chatDragged = false;
			void importVideoEditAttachment(Array.from(e.dataTransfer.files));
			return;
		}
		if (videoEditActive) return;
		const textData = e.dataTransfer?.getData('text/plain');
		if (!textData) return;

		let data;
		try {
			data = JSON.parse(textData);
		} catch {
			return; // Not JSON — let the default behavior handle it
		}

		if (data?.type !== 'chat' || typeof data?.id !== 'string' || !data.id) return;

		// It's a chat drop — prevent the text from being inserted
		e.preventDefault();
		e.stopPropagation();
		chatDragged = false;

		// Ignore current conversation
		if (data.id === $chatId) return;

		// Ignore duplicates
		if (files.find((f) => f.id === data.id) || pendingChatAttachments.has(data.id)) return;
		const destination = $chatId;
		pendingChatAttachments.add(data.id);
		try {
			const chat = await getChatById(localStorage.token, data.id);
			if (!chat || $chatId !== destination || files.some((file) => file.id === data.id)) return;
			files = [
				...files,
				{
					type: 'chat',
					id: chat.id,
					name: chat.title,
					title: chat.title,
					updated_at: chat.updated_at,
					description: dayjs(chat.updated_at * 1000).fromNow(),
					status: 'processed'
				}
			];
		} catch (error) {
			if ($chatId === destination) toast.error(String(error));
		} finally {
			pendingChatAttachments.delete(data.id);
		}
	};

	const onKeyDown = (e: KeyboardEvent) => {
		if (e.key === 'Shift') {
			shiftKey = true;
		}

		// Cmd/Ctrl+Shift+L (legacy hotkey kept for no-op)
		if (e.key.toLowerCase() === 'l' && (e.metaKey || e.ctrlKey) && e.shiftKey) {
			e.preventDefault();
			return;
		}

		if (e.key === 'Escape') {
			console.log('Escape');
			dragged = false;
		}
	};

	const onKeyUp = (e: KeyboardEvent) => {
		if (e.key === 'Shift') {
			shiftKey = false;
		}
	};

	const onFocus = () => {};

	const onBlur = () => {
		shiftKey = false;
	};

	onMount(() => {
		videoPreferencesMounted = true;
		videoPreferencesChatId = $chatId;
		restoreVideoPreferences();

		suggestions = [
			{
				char: '@',
				render: getSuggestionRenderer(CommandSuggestionList, {
					i18n,
					onSelect: (e) => {
						const { type, data } = e;

						if (type === 'model') {
							atSelectedModel = data;
						}

						document.getElementById('chat-input')?.focus();
					},

					insertTextHandler: insertTextAtCursor,
					onUpload: (e) => {
						const { type, data } = e;

						if (type === 'file') {
							if (files.find((f) => f.id === data.id)) {
								return;
							}
							files = [
								...files,
								{
									...data,
									status: 'processed'
								}
							];
						} else {
							onUpload(e);
						}
					}
				})
			},
			{
				char: '#',
				render: getSuggestionRenderer(CommandSuggestionList, {
					i18n,
					onSelect: (e) => {
						const { type, data } = e;

						if (type === 'model') {
							atSelectedModel = data;
						}

						document.getElementById('chat-input')?.focus();
					},

					insertTextHandler: insertTextAtCursor,
					onUpload: (e) => {
						const { type, data } = e;

						if (type === 'file') {
							if (files.find((f) => f.id === data.id)) {
								return;
							}
							files = [
								...files,
								{
									...data,
									status: 'processed'
								}
							];
						} else {
							onUpload(e);
						}
					}
				})
			},
			{
				char: '$',
				render: getSuggestionRenderer(CommandSuggestionList, {
					i18n,
					onSelect: (e) => {
						document.getElementById('chat-input')?.focus();
					},

					insertTextHandler: insertTextAtCursor,
					onUpload: () => {}
				})
			}
		];
		loaded = true;

		window.setTimeout(() => {
			const chatInput = document.getElementById('chat-input');
			chatInput?.focus();
		}, 0);

		window.addEventListener('keydown', onKeyDown);
		window.addEventListener('keyup', onKeyUp);

		window.addEventListener('focus', onFocus);
		window.addEventListener('blur', onBlur);

		let isDestroyed = false;
		let dropzoneElement: HTMLElement | null = null;
		let inputDropzoneElement: HTMLElement | null = null;
		const initialize = async () => {
			await tick();
			if (isDestroyed) return;

			dropzoneElement = document.getElementById('chat-pane');
			if (dropzoneElement) {
				dropzoneElement.addEventListener('dragover', onDragOver);
				dropzoneElement.addEventListener('drop', onDrop);
				dropzoneElement.addEventListener('dragleave', onDragLeave);
			}

			inputDropzoneElement = document.getElementById('message-input-container');
			if (inputDropzoneElement) {
				inputDropzoneElement.addEventListener('dragover', onInputDragOver, true);
				inputDropzoneElement.addEventListener('drop', onInputDrop, true);
				inputDropzoneElement.addEventListener('dragleave', onInputDragLeave);
			}

			tools.set(await getTools(localStorage.token));
		};
		initialize();

		return () => {
			isDestroyed = true;

			window.removeEventListener('keydown', onKeyDown);
			window.removeEventListener('keyup', onKeyUp);

			window.removeEventListener('focus', onFocus);
			window.removeEventListener('blur', onBlur);

			if (dropzoneElement) {
				dropzoneElement.removeEventListener('dragover', onDragOver);
				dropzoneElement.removeEventListener('drop', onDrop);
				dropzoneElement.removeEventListener('dragleave', onDragLeave);
			}

			if (inputDropzoneElement) {
				inputDropzoneElement.removeEventListener('dragover', onInputDragOver, true);
				inputDropzoneElement.removeEventListener('drop', onInputDrop, true);
				inputDropzoneElement.removeEventListener('dragleave', onInputDragLeave);
			}
		};
	});
	import HaruVoice from './MessageInput/HaruVoice.svelte';
	import ComposerDictation, { openDictationRecorder } from './MessageInput/ComposerDictation.svelte';
	import VoiceMode from '$lib/components/icons/VoiceMode.svelte';

	let showHaruVoice = false;
	let videoEditorMode = 'generate';
	$: videoEditActive = videoGenerationEnabled && videoEditorMode === 'edit';
	$: composerPromptHidden = imagePromptHidden || videoEditActive;
	const videoModes = [{ id: 'generate', label: 'Neve Video' }, { id: 'edit', label: 'Neve Studio' }];
	async function openVideoModeMenu() {
		closeComposerDropdowns();
		showVideoModeDropdown = true;
		await tick();
		videoModeMenu?.querySelector<HTMLElement>('[aria-checked="true"]')?.focus({ preventScroll: true });
	}
	function moveVideoModeFocus(event: KeyboardEvent) {
		if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return;
		const options = Array.from(videoModeMenu.querySelectorAll<HTMLButtonElement>('button'));
		const active = options.indexOf(document.activeElement as HTMLButtonElement);
		const next = event.key === 'Home' ? 0 : event.key === 'End' ? options.length - 1
			: (active + (event.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length;
		event.preventDefault();
		options[next]?.focus({ preventScroll: true });
	}
	let showVideoEditor = false;
	let studioSession = 0;
	let VideoEditor: typeof import('./MessageInput/NeveEdit.svelte').default | undefined;
	let videoEditor: { importFiles: (files: File[], appendToTimeline?: boolean, replaceStagedId?: string) => Promise<EditAsset[]>; removeStagedAsset: (id: string) => void };
	let videoEditAttachment: EditAsset | undefined;
	let importingVideoEditAttachment = false;
	async function loadVideoEditor() {
		VideoEditor ??= (await import('./MessageInput/NeveEdit.svelte')).default;
		await tick();
	}
	async function openVideoEditor() {
		try {
			closeComposerDropdowns();
			clearVideoEditorDrag();
			await loadVideoEditor();
			showVideoEditor = true;
		} catch { toast.error($i18n.t('Could not open Neve Studio.')); }
	}
	function clearVideoEditorDrag() {
		dragged = false;
		chatDragged = false;
	}
	async function importVideoEditAttachment(selected: File[]) {
		if (!selected.length || importingVideoEditAttachment || dictation) return;
		const file = selected[0];
		if (!(file.type.startsWith('video/') || (!file.type || file.type === 'application/octet-stream') &&
			/\.(mp4|mov|mkv|webm|avi|m4v|mts|m2ts|mpg|mpeg|ogv|flv|3gp)$/i.test(file.name))) {
			toast.error($i18n.t('Choose a video file.'));
			return;
		}
		const destination = $chatId;
		importingVideoEditAttachment = true;
		try {
			await loadVideoEditor();
			const [asset] = await videoEditor.importFiles([file], true, videoEditAttachment?.id);
			if (asset && destination === $chatId) videoEditAttachment = asset;
		} catch (error) {
			toast.error($i18n.t(error instanceof Error ? error.message : 'Could not open this video.'));
		} finally { importingVideoEditAttachment = false; }
	}
	let dictation: { chat: typeof $chatId; compact: boolean; recorder: MediaRecorder } | null = null;
	let pendingDictation: { chat: typeof $chatId } | null = null;
	$: if (dictation && (dictation.chat !== $chatId || !loaded || composerPromptHidden)) dictation = null;
	$: if (pendingDictation && (pendingDictation.chat !== $chatId || !loaded || composerPromptHidden || showHaruVoice)) pendingDictation = null;
	onDestroy(() => { pendingDictation = null; });
	$: offerVoice = !responseInProgress && !prompt.trim() && !files.length && !canSubmitMessage &&
		!uploadPending && !pendingImageAttachments && !composerPromptHidden;

	async function beginDictation() {
		if (dictation || pendingDictation || showHaruVoice || composerPromptHidden) return;
		const attempt = pendingDictation = { chat: $chatId };
		try {
			const recorder = await openDictationRecorder();
			if (pendingDictation !== attempt || attempt.chat !== $chatId || !loaded || composerPromptHidden || showHaruVoice) {
				recorder.stream.getTracks().forEach((track) => track.stop());
				return;
			}
			closeComposerDropdowns();
			showTokenPopup = false;
			dictation = { chat: attempt.chat, compact: isCompact, recorder };
		} catch {
			if (pendingDictation === attempt) toast.error($i18n.t('Microphone access was not available.'));
		} finally {
			if (pendingDictation === attempt) pendingDictation = null;
		}
	}

	async function finishDictation(text?: string) {
		const session = dictation;
		dictation = null;
		await tick();
		if (!session || session.chat !== $chatId || dictation || composerPromptHidden || !loaded) return;
		if (text) chatInputElement?.appendPlainText(text);
		else chatInputElement?.focus();
	}
</script>

{#if showHaruVoice}
	{#key $chatId}
		<HaruVoice bind:show={showHaruVoice} />
	{/key}
{/if}

{#if VideoEditor}
	{#key studioSession}
	<svelte:component this={VideoEditor} bind:this={videoEditor} bind:show={showVideoEditor} hasComposerAttachment={!!videoEditAttachment} onFileDragHandled={clearVideoEditorDrag}
		onDiscard={() => { videoEditAttachment = undefined; showVideoEditor = false; studioSession++; }}
		onRemoveAsset={(id) => { if (videoEditAttachment?.id === id) videoEditAttachment = undefined; }} />
	{/key}
{/if}

{#snippet voiceButton()}
	<Tooltip content={$i18n.t('Voice mode')}>
		<button id="send-message-button" type="button" aria-label={$i18n.t('Voice mode')}
			class="grid size-8 shrink-0 place-items-center self-center rounded-full bg-black p-0 text-white transition hover:bg-gray-900 dark:bg-white dark:text-black dark:hover:bg-gray-100"
			on:click={() => showHaruVoice = true}><VoiceMode /></button>
	</Tooltip>
{/snippet}

{#snippet dictateButton()}
	{#if !composerPromptHidden}
		<Tooltip content={$i18n.t('Dictate')}>
			<button type="button" class="composer-dictate-button grid size-8 shrink-0 place-items-center rounded-full text-gray-600 hover:bg-black/5 dark:text-gray-300 dark:hover:bg-white/10"
				aria-label={$i18n.t('Dictate')} on:click={beginDictation}>
				<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"
					stroke-linecap="round" stroke-linejoin="round" class="size-[20px]" aria-hidden="true">
					<rect x="9" y="3" width="6" height="11" rx="3" />
					<path d="M5 10v2a7 7 0 0 0 14 0v-2m-7 9v3" />
				</svg>
			</button>
		</Tooltip>
	{/if}
{/snippet}

{#snippet usageIndicator()}
{#if history?.currentId && !isWaitingForHardware(meterReply) && (lastUsage || chatContextWindow || sharedUsage || usageDetails.input > 0 || usageDetails.speed !== null) && !stableDiffusionEnabled && !videoGenerationEnabled && !model3dEnabled}
	{@const ownTokens = displayedTotals.own}
	{@const contextWindow = chatContextWindow ?? sharedUsage?.capacity}
	{@const tip = history.messages?.[history.currentId]}
	{@const finished = tip?.role === 'assistant' && tip.done}
	{@const colorUsedTokens = tip?.role === 'assistant' && !finished && !tip.error}
	{@const exhausted = finished && tip.error !== true && !!tip.content?.trim() && (tip.finish_reason === 'context_limit' || (tip.error && isContextSizeError(tip.error)))}
	{@const activeShared = finished ? 0 : displayedTotals.liveShared}
	{@const contextTokens = exhausted && contextWindow ? contextWindow : ownTokens}
	{@const occupiedEstimate = ownTokens + activeShared}
	{@const uncertain = !exhausted && !!contextWindow && occupiedEstimate > contextWindow}
	{@const usageRatio = exhausted ? 1 : contextWindow && !uncertain ? occupiedEstimate / contextWindow : 0}
	{@const remainingRatio = contextWindow && !uncertain ? 1 - usageRatio : null}
	{@const splitLiveUsage = activeShared > 0}
	{@const blueShare = splitLiveUsage ? activeShared / occupiedEstimate : 0}
	{@const solidRatio = usageRatio * (1 - blueShare)}
	{@const ringRadius = 9}
	{@const circumference = 2 * Math.PI * ringRadius}
	{@const strokeOffset = circumference * (1 - solidRatio)}
	{@const pressure = splitLiveUsage && contextWindow && !uncertain
		? ownTokens / Math.max(1, contextWindow - activeShared) : usageRatio}
	{@const warningColor = pressure > 0.9 ? '#ef4444' : pressure > 0.7 ? '#f59e0b' : undefined}
	<!-- svelte-ignore a11y-no-static-element-interactions -->
	<div
		class="relative flex items-center self-center"
		style="margin-left: -2px; margin-right: 3px;"
		data-token-usage-trigger
		role={$mobile ? 'button' : undefined}
		tabindex={$mobile ? 0 : undefined}
		aria-label={$mobile ? $i18n.t('Uso de tokens') : undefined}
		aria-expanded={$mobile ? showTokenPopup : undefined}
		on:mouseenter={() => { if (!$mobile) showTokenPopup = true; }}
		on:mouseleave={() => { if (!$mobile) showTokenPopup = false; }}
		on:click={(event) => { if ($mobile && !(event.target as Element).closest('[data-token-usage-popup]')) showTokenPopup = !showTokenPopup; }}
		on:keydown={(event) => { if ($mobile && ['Enter', ' '].includes(event.key)) { event.preventDefault(); showTokenPopup = !showTokenPopup; } }}
	>
		<div class="flex items-center gap-1 px-1 cursor-default select-none">
			<svg width="24" height="24" viewBox="0 0 22 22" class="shrink-0">
				<circle
					cx="11"
					cy="11"
					r={ringRadius}
					fill="none"
					stroke="currentColor"
					stroke-width="2"
					class="text-gray-200 dark:text-gray-700"
				/>
				{#if splitLiveUsage && usageRatio > 0}
					<circle data-token-shared-arc cx="11" cy="11" r={ringRadius} fill="none" stroke="currentColor"
						class="text-blue-600 dark:text-blue-400" stroke-width="2"
						stroke-dasharray="{circumference * usageRatio * blueShare} {circumference}" stroke-dashoffset={-circumference * usageRatio * (1 - blueShare)}
						transform="rotate(-90 11 11)" />
				{/if}
				{#if solidRatio > 0 || !splitLiveUsage}
				<circle
					cx="11"
					cy="11"
					r={ringRadius}
					fill="none"
					stroke={warningColor ?? '#6b7280'}
					stroke-width="2"
					stroke-linecap="round"
					stroke-dasharray={circumference}
					stroke-dashoffset={strokeOffset}
					transform="rotate(-90 11 11)"
					class="transition-all duration-500"
				/>
				{/if}
			</svg>
		</div>

		{#if showTokenPopup}
			<div
				class="fixed z-[10030] w-[266px] rounded-2xl border border-gray-200 dark:border-white/10 bg-white dark:bg-[#242424] shadow-xl p-[16px] text-[0.8125rem] leading-5 text-gray-500 dark:text-gray-400"
				data-token-usage-popup
				use:viewportDropdown={{ tokenUsage: true }}
				style="font-family: 'Segoe UI', sans-serif;"
				transition:fly={{ y: 4, duration: 150 }}
			>
				<div class="flex items-center justify-between">
					<span>{$i18n.t('Remaining usage')}</span>
					<span class="font-semibold tabular-nums">{remainingRatio === null ? '--' : remainingFormat.format(remainingRatio)}</span>
				</div>
				<div dir="ltr" class="flex h-2 w-full my-2 overflow-hidden rounded-full bg-gray-200 dark:bg-white/15" aria-hidden="true">
					<div class="h-full rounded-l-full bg-gray-500 dark:bg-gray-400 transition-[width] duration-200 motion-reduce:transition-none" class:rounded-r-full={!splitLiveUsage} style:background-color={warningColor} style="width: {(remainingRatio ?? 0) * 100}%" />
					{#if splitLiveUsage && contextWindow && remainingRatio !== null}
						<div data-token-shared-segment class="h-full rounded-r-full bg-blue-500 dark:bg-blue-400 transition-[width] duration-200 motion-reduce:transition-none" style="width: {activeShared / contextWindow * 100}%" />
					{/if}
				</div>
				<div class="relative top-[3px] flex items-center justify-between">
					<span>{$i18n.t('Context')}</span>
					<span class="font-semibold tabular-nums text-gray-800 dark:text-gray-100"><span class={colorUsedTokens ? 'text-gray-500 dark:text-gray-400' : undefined} style:color={colorUsedTokens ? warningColor : undefined}>{contextWindow && contextTokens > contextWindow ? '--' : formatTokens(contextTokens)}</span> / {contextWindow ? formatTokens(contextWindow) : '--'}</span>
				</div>
				{#each activeShared ? [activeShared] : [] as tokens ('shared')}
					<div class="relative top-[3px] flex items-center justify-between pt-2.5" transition:slide={{duration: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 180}}>
						<span>{$i18n.t('Shared')}</span>
						<span class="font-semibold tabular-nums text-blue-600 dark:text-blue-400">{formatTokens(tokens)}</span>
					</div>
				{/each}
				{#if usageDetails.input > 0 || usageDetails.speed !== null}
					<div class="mt-4 space-y-2.5 border-t border-gray-200 pt-4 dark:border-white/10">
						{#if usageDetails.input > 0}
							<div class="relative -top-[3px] flex items-center justify-between">
								<span>{$i18n.t('Input')}</span>
								<span class="font-semibold tabular-nums text-gray-800 dark:text-gray-100">{formatTokens(usageDetails.input)}</span>
							</div>
						{/if}
						{#if usageDetails.speed !== null}
							<div class="relative -top-[3px] flex items-center justify-between">
								<span>Tokens/s</span>
								<span class="font-semibold tabular-nums text-gray-800 dark:text-gray-100">{usageDetails.speed}</span>
							</div>
						{/if}
					</div>
				{/if}
			</div>
		{/if}
	</div>
{/if}
{/snippet}

<svelte:window
	on:dragend|capture={() => { chatDragged = false; }}
	on:resize={closeComposerDropdowns}
	on:paste={pasteImageOverComposer}
	on:keydown={(event) => {
		imageComposerEnter(event);
		if (event.key === 'Escape') {
			if ($mobile) showTokenPopup = false;
			if (showVideoModeDropdown) {
				showVideoModeDropdown = false;
				videoModeButton?.focus({ preventScroll: true });
			}
		}
	}}
	on:click={(e) => {
		if ($mobile && showTokenPopup && !(e.target as Element).closest('[data-token-usage-trigger], [data-token-usage-popup]')) showTokenPopup = false;
		if (
			showImageQualityDropdown &&
			!(e.target as HTMLElement).closest(
				'#image-quality-dropdown-container, [data-composer-dropdown-anchor="image-quality-dropdown-container"]'
			)
		) {
			showImageQualityDropdown = false;
		}
		if (
			showImageResolutionDropdown &&
			!(e.target as HTMLElement).closest(
				'#image-resolution-dropdown-container, [data-composer-dropdown-anchor="image-resolution-dropdown-container"]'
			)
		) {
			showImageResolutionDropdown = false;
		}
		if (
			showVideoModeDropdown &&
			!(e.target as Element).closest('#video-mode-dropdown-container, [data-composer-dropdown-anchor="video-mode-dropdown-container"]')
		) {
			showVideoModeDropdown = false;
		}
		if (
			showVideoResolutionDropdown &&
			!(e.target as HTMLElement).closest(
				'#video-resolution-dropdown-container, [data-composer-dropdown-anchor="video-resolution-dropdown-container"]'
			)
		) {
			showVideoResolutionDropdown = false;
		}
		if (
			showVideoAspectRatioDropdown &&
			!(e.target as HTMLElement).closest(
				'#video-aspect-ratio-dropdown-container, [data-composer-dropdown-anchor="video-aspect-ratio-dropdown-container"]'
			)
		) {
			showVideoAspectRatioDropdown = false;
		}
		if (showThinkingDropdown) {
			const container = document.getElementById('thinking-dropdown-container');
			if (
				container &&
				!container.contains(e.target as Node) &&
				!(e.target as HTMLElement).closest(
					'[data-composer-dropdown-anchor="thinking-dropdown-container"]'
				)
			) {
				showThinkingDropdown = false;
			}
		}
	}}
/>

<ToolServersModal bind:show={showTools} {selectedToolIds} />

{#if imageModeHasEditor(activeImageMode)&&imageModeFiles(files).length}
	<ImageModeEditor bind:show={showImageModeEditor} bind:options={stableDiffusionModeOptions} {files} disabled={responseInProgress || uploadPending || pendingImageAttachments > 0} />
{/if}

<InputVariablesModal
	bind:show={showInputVariablesModal}
	variables={inputVariables}
	onSave={inputVariablesModalCallback}
/>

<ValvesModal
	bind:show={showValvesModal}
	userValves={true}
	id={selectedValvesItemId ?? null}
	on:save={async () => {
		await tick();
	}}
	on:close={() => {}}
/>

<InputModal
	bind:show={showInputModal}
	bind:value={prompt}
	bind:inputContent
	onChange={(content) => {
		console.log(content);
		chatInputElement?.setContent(content?.json ?? null);
	}}
	onClose={async () => {
		await tick();
		chatInputElement?.focus();
	}}
/>

{#if loaded}
	<div class="w-full font-primary" data-composer-root data-ongoing={Boolean(history?.currentId)} data-generating={responseInProgress}>
		<div class=" mx-auto inset-x-0 bg-transparent flex justify-center">
			<div
				class="flex flex-col px-3 {($settings?.widescreenMode ?? null)
					? 'max-w-full'
					: 'max-w-2xl'} w-full"
			>
				<div class="relative">
					{#if (showScrollToBottomButton || (!onScrollToBottom && autoScroll === false)) && history?.currentId}
						<div
							class=" absolute -top-12 left-0 right-0 flex justify-center z-30 pointer-events-none"
						>
							<button
								class=" bg-white border border-gray-100 dark:border-none dark:bg-white/20 p-1.5 rounded-full pointer-events-auto"
								data-scroll-to-bottom
								on:click={() => {
									if (onScrollToBottom) {
										onScrollToBottom();
									} else {
										autoScroll = true;
										scrollToBottom();
									}
								}}
							>
								<svg
									xmlns="http://www.w3.org/2000/svg"
									viewBox="0 0 20 20"
									fill="currentColor"
									class="w-5 h-5"
								>
									<path
										fill-rule="evenodd"
										d="M10 3a.75.75 0 01.75.75v10.638l3.96-4.158a.75.75 0 111.08 1.04l-5.25 5.5a.75.75 0 01-1.08 0l-5.25-5.5a.75.75 0 111.08-1.04l3.96 4.158V3.75A.75.75 0 0110 3z"
										clip-rule="evenodd"
									/>
								</svg>
							</button>
						</div>
					{/if}
				</div>
			</div>
		</div>

		<div class="bg-transparent">
			<div
				class="{($settings?.widescreenMode ?? null)
					? 'max-w-full'
					: 'max-w-2xl'} px-2.5 mx-auto inset-x-0"
			>
				<div class="">
					<input
						bind:this={filesInputElement}
						bind:files={inputFiles}
						type="file"
						accept={videoEditActive ? 'video/*,.mkv,.avi,.mov,.webm,.mts,.m2ts' : mediaAttachmentPolicy?.accept ?? undefined}
						hidden
						multiple={!videoEditActive && mediaAttachmentPolicy?.maxCount !== 1}
						on:change={async () => {
							if (inputFiles && inputFiles.length > 0) {
								const _inputFiles = Array.from(inputFiles);
								inputFilesHandler(_inputFiles);
							} else {
								toast.error($i18n.t(`File not found.`));
							}

							filesInputElement.value = '';
						}}
					/>

					<form
						class="relative w-full flex flex-col gap-1.5"
						on:submit|preventDefault={() => {
							// check if selectedModels support image input
							if (!sendDisabled && canSubmitMessage) {
									submitComposer();
							}
						}}
					>
						<button
							id="generate-message-pair-button"
							class="hidden"
							on:click={() => createMessagePair(prompt)}
						/>

						<!-- Queued messages display -->
						{#if messageQueue.length > 0}
							<div
								class="absolute bottom-full left-0 right-0 z-30 mx-2 mb-2.5 max-h-[25vh] overflow-x-hidden overflow-y-auto rounded-2xl border border-gray-100 bg-white px-1.5 py-0.5 dark:border-gray-800/50 dark:bg-gray-900/60"
							>
								{#each messageQueue as queuedMessage (queuedMessage.id)}
									<QueuedMessageItem
										id={queuedMessage.id}
										content={queuedMessage.prompt}
										files={queuedMessage.files}
										onSendNow={onQueueSendNow}
										onEdit={onQueueEdit}
										onDelete={onQueueDelete}
									/>
								{/each}
							</div>
						{/if}

						<div
							id="message-input-container"
							bind:this={composerSurface}
							inert={!!dictation}
							class:composer-dictating={!!dictation}
							class:composer-dictating-expanded={!!dictation && !dictation.compact}
							tabindex={imagePromptHidden ? -1 : undefined}
							use:animateComposerHeight={{ key: `${isCompact}:${isInputMultiline}:${composerContentRevision}:${stableDiffusionQuality}:${webSearchEnabled}:${deepSearchEnabled}:${learningEnabled}:${fileGenerationEnabled}:${stableDiffusionEnabled}:${musicGenerationEnabled}:${videoGenerationEnabled}:${selectedToolIds.length}`, context: `${$chatId}:${selectedModels.join(',')}`, conversation: $chatId }}
							class="min-h-0 flex-none flex {isCompact
								? 'flex-row items-center rounded-full'
								: 'flex-col rounded-3xl'} relative z-40 w-full shadow-lg border {chatDragged
								? 'border-blue-400 dark:border-blue-500 ring-2 ring-blue-300/50 dark:ring-blue-500/30'
								: $temporaryChatEnabled
									? 'border-dashed border-gray-100 dark:border-gray-800 focus-within:border-gray-200 focus-within:dark:border-gray-700'
									: 'border-gray-100/30 dark:border-gray-850/30 focus-within:border-gray-100 focus-within:dark:border-gray-800'}  transition {isCompact
								? 'px-1 py-2'
								: 'px-1'} bg-gray-50 dark:bg-gray-850 dark:text-gray-100"
							dir={$settings?.chatDirection ?? 'auto'}
						>
							{#if !isCompact}
								{#if atSelectedModel !== undefined}
									<div class="px-3 pt-3 text-left w-full flex flex-col z-10">
										<div class="flex items-center justify-between w-full">
											<div class="pl-[1px] flex items-center gap-2 text-sm dark:text-gray-500">
												<img
													alt="model profile"
													class="size-3.5 max-w-[28px] object-cover rounded-full"
													src={`${NEVEAI_API_BASE_URL}/models/model/profile/image?id=${$models.find((model) => model.id === atSelectedModel.id).id}&lang=${$i18n.language}`}
												/>
												<div class="translate-y-[0.5px]">
													<span class="">{atSelectedModel.name}</span>
												</div>
											</div>
											<div>
												<button
													class="flex items-center dark:text-gray-500"
													on:click={() => {
														atSelectedModel = undefined;
													}}
												>
													<XMark />
												</button>
											</div>
										</div>
									</div>
								{/if}

								{#if videoEditActive}
									<VideoEditSlots asset={videoEditAttachment} busy={importingVideoEditAttachment}
										onImport={importVideoEditAttachment} onEdit={openVideoEditor} onRemove={() => {
											if (videoEditAttachment) videoEditor.removeStagedAsset(videoEditAttachment.id);
											videoEditAttachment = undefined;
										}} />
								{:else if model3dEnabled}
									<Model3dViewSlots bind:this={meshSlots} bind:files bind:busy={meshSlotsBusy} uploadFiles={processInputFiles} disabled={uploadPending || pendingImageAttachments > 0 || files.some(file => file.status === 'uploading')} />
								{:else if imageSwapActive || restoreActive || imageModeHasEditor(activeImageMode)}
									<ImageSwapSlots bind:files mode={stableDiffusionModeOptions.mode as 'outfit'|'body'|'restore'|'inpaint'|'outpaint'} options={stableDiffusionModeOptions} onEdit={openImageModeEditor} uploadFiles={inputFilesHandler} disabled={uploadPending || pendingImageAttachments > 0 || files.some(file => file.status === 'uploading')} />
								{:else if files.length > 0}
									<div
										class="composer-attachment-strip attachment-strip mx-2 mt-2.5 mb-1 px-1 pt-1 pb-1 flex min-w-0 max-w-full items-start flex-nowrap gap-2 overflow-x-auto overflow-y-hidden"
										dir={$settings?.chatDirection ?? 'auto'}
										use:attachmentScroller
									>
										{#each files as file, fileIdx (file.itemId || file.id || file)}
											{#if file.type === 'image' || (file?.content_type ?? '').startsWith('image/')}
												{@const fileUrl =
													!file.url ? '' : file.url.startsWith('data') || file.url.startsWith('http')
														? file.url
														: `${NEVEAI_API_BASE_URL}/files/${file.url}${file?.content_type ? '/content' : ''}`}
												<div class="relative group group/attachment shrink-0">
													<div class="relative flex items-center">
														<Image
															src={fileUrl}
															attachmentLoading={true}
															alt=""
															imageClassName="composer-image-thumbnail rounded-lg object-cover"
														/>
														{#if !stableDiffusionEnabled && !videoGenerationEnabled && !model3dEnabled && (atSelectedModel ? visionCapableModels.length === 0 : selectedModels.length !== visionCapableModels.length)}
															<Tooltip
																className=" absolute top-1 left-1"
																content={$i18n.t('{{ models }}', {
																	models: [
																		...(atSelectedModel ? [atSelectedModel] : selectedModels)
																	]
																		.filter((id) => !visionCapableModels.includes(id))
																		.join(', ')
																})}
															>
																<svg
																	xmlns="http://www.w3.org/2000/svg"
																	viewBox="0 0 24 24"
																	fill="currentColor"
																	aria-hidden="true"
																	class="size-4 fill-yellow-300"
																>
																	<path
																		fill-rule="evenodd"
																		d="M9.401 3.003c1.155-2 4.043-2 5.197 0l7.355 12.748c1.154 2-.29 4.5-2.599 4.5H4.645c-2.309 0-3.752-2.5-2.598-4.5L9.4 3.003ZM12 8.25a.75.75 0 0 1 .75.75v3.75a.75.75 0 0 1-1.5 0V9a.75.75 0 0 1 .75-.75Zm0 8.25a.75.75 0 1 0 0-1.5.75.75 0 0 0 0 1.5Z"
																		clip-rule="evenodd"
																	/>
																</svg>
															</Tooltip>
														{/if}
													</div>
													<AttachmentRemoveButton
															label={$i18n.t('Remove file')}
															on:click={() => {
																files.splice(fileIdx, 1);
																files = files;
															}}
													/>
												</div>
											{:else}
												<FileItem
													className="shrink-0"
													composerTile={true}
													inputChip={true}
													item={file}
													name={file.name}
													type={file.type}
													size={file?.size}
													loading={file.status === 'uploading'}
													dismissible={true}
													edit={true}
													small={true}
													modal={['file', 'collection'].includes(file?.type)}
													on:dismiss={async () => {
														// Remove from UI state
														files.splice(fileIdx, 1);
														files = files;
													}}
													on:click={() => {
														console.log(file);
													}}
												/>
											{/if}
										{/each}
									</div>
								{/if}
							{/if}

							{#if isCompact}
								<div class="composer-compact-add message-input-add-control shrink-0">
								<InputMenu
									above={Boolean(history?.currentId)}
									bind:files
									{mediaAttachmentPolicy}
									selectedModels={atSelectedModel ? [atSelectedModel.id] : selectedModels}
									{fileUploadCapableModels}
									uploadFilesHandler={() => {
										filesInputElement.click();
									}}
									{onUpload}
									onClose={async () => {
										await tick();
										const chatInput = document.getElementById('chat-input');
										chatInput?.focus();
									}}
									{showWebSearchButton}
									{showLearningButton}
									{showFileGenerationButton}
									{showStableDiffusionButton}
									{showMusicGenerationButton}
									{showVideoGenerationButton}
									bind:selectedToolIds
									bind:webSearchEnabled
									bind:deepSearchEnabled
									bind:learningEnabled
									bind:fileGenerationEnabled
									bind:stableDiffusionEnabled
									bind:musicGenerationEnabled
									bind:videoGenerationEnabled
									bind:model3dEnabled
									showModel3dButton={!!$config?.features?.enable_model3d_generation && $_user?.role === 'admin'}
									{onNativeIntegrationChange}
									onShowValves={(e) => {
										const { type, id } = e;
										selectedValvesItemId = id;
										showValvesModal = true;
									}}
								>
									<div
										id="input-menu-button"
										class="bg-transparent hover:bg-gray-100 text-gray-700 dark:text-white dark:hover:bg-gray-800 rounded-full size-8 flex justify-center items-center outline-hidden focus:outline-hidden"
									>
										<PlusAlt className="composer-add-icon size-5.5" />
									</div>
								</InputMenu>
								</div>
							{/if}

						<div class="composer-editor {isCompact ? 'flex-1 min-w-0 px-1 flex items-center' : 'px-2.5'}" class:hidden={composerPromptHidden} inert={composerPromptHidden}>
								<div
									bind:this={chatInputContainerEl}
									use:composerTextViewport={composerContentRevision}
									use:compactInputSize={isCompact}
									class="chat-input-scroll rtl:text-right ltr:text-left bg-transparent dark:text-gray-100 outline-hidden w-full px-1 resize-none h-fit max-h-47 overflow-auto {!hasComposerAttachmentArea
										? atSelectedModel !== undefined
											? 'pt-1.5'
											: isCompact
												? ''
												: 'pt-2.5'
										: ''} {isCompact ? '' : 'pb-1'}"
									id="chat-input-container"
								>
									{#if suggestions}
										{#key $settings?.richTextInput ?? false}
											{#key $settings?.showFormattingToolbar ?? false}
												<RichTextInput
													bind:this={chatInputElement}
													id="chat-input"
													editable={!showInputModal}
													onChange={(content) => {
														if (prompt !== content.md) composerContentRevision++;
														prompt = content.md;
														inputContent = content;
														command = getCommand();

														const nodes = content.json?.content;
														const isEmpty =
															!nodes ||
															nodes.length === 0 ||
															(nodes.length === 1 &&
																(!nodes[0].content || nodes[0].content.length === 0));

														if (isEmpty) {
															isInputMultiline = false;
															return;
														}

														const hasStructural =
															nodes.length > 1 ||
															(Array.isArray(nodes[0].content) &&
																nodes[0].content.some((n) => n.type === 'hardBreak'));

														if (hasStructural) {
															isInputMultiline = true;
															return;
														}

														// Visual wrapping: only escalate, never de-escalate
														// (expanded layout width differs from compact, causing oscillation)
														tick().then(() => expandWrappedInput());
													}}
													json={true}
													richText={$settings?.richTextInput ?? false}
													messageInput={true}
													showFormattingToolbar={$settings?.showFormattingToolbar ?? false}
													floatingMenuPlacement={'top-start'}
													insertPromptAsRichText={$settings?.insertPromptAsRichText ?? false}
													shiftEnter={!($settings?.ctrlEnterToSend ?? false) &&
														!$mobile &&
														!(
															'ontouchstart' in window ||
															navigator.maxTouchPoints > 0 ||
									(navigator as any).msMaxTouchPoints > 0
														)}
													placeholder={placeholder ? placeholder : $i18n.t('Send a Message')}
													largeTextAsFile={!shiftKey &&
														!stableDiffusionEnabled &&
														!musicGenerationEnabled &&
														!videoGenerationEnabled}
													autocomplete={$config?.features?.enable_autocomplete_generation &&
														($settings?.promptAutocomplete ?? false)}
													generateAutoCompletion={async (text) => {
														if (selectedModelIds.length === 0 || !selectedModelIds.at(0)) {
															toast.error($i18n.t('Please select a model first.'));
														}

														const res = await generateAutoCompletion(
															localStorage.token,
															selectedModelIds.at(0),
															text,
															history?.currentId
																? createMessagesList(history, history.currentId)
																: null
														).catch((error) => {
															console.log(error);

															return null;
														});

														console.log(res);
														return res;
													}}
													{suggestions}
													oncompositionstart={() => (isComposing = true)}
													oncompositionend={(e) => {
														compositionEndedAt = e.timeStamp;
														isComposing = false;
													}}
													on:keydown={async (e) => {
												const keyboardEvent = e.detail.event as KeyboardEvent;

												const isCtrlPressed = keyboardEvent.ctrlKey || keyboardEvent.metaKey;
														const suggestionsContainerElement =
															document.getElementById('suggestions-container');

												if (keyboardEvent.key === 'Escape') {
															stopResponse();
														}

												if (prompt === '' && keyboardEvent.key == 'ArrowUp') {
													keyboardEvent.preventDefault();

															const userMessageElement = [
																...document.getElementsByClassName('user-message')
															]?.at(-1);

															if (userMessageElement) {
																userMessageElement.scrollIntoView({ block: 'center' });
																const editButton = [
																	...document.getElementsByClassName('edit-user-message-button')
																]?.at(-1);

																		(editButton as HTMLElement | undefined)?.click();
															}
														}

														if (!suggestionsContainerElement) {
															if (
																!$mobile ||
																!(
																	'ontouchstart' in window ||
																	navigator.maxTouchPoints > 0 ||
																	(navigator as any).msMaxTouchPoints > 0
																)
															) {
														if (inOrNearComposition(keyboardEvent)) {
																	return;
																}

																// Uses keyCode '13' for Enter key for chinese/japanese keyboards.
																//
																// Depending on the user's settings, it will send the message
																// either when Enter is pressed or when Ctrl+Enter is pressed.
																const enterPressed =
																	($settings?.ctrlEnterToSend ?? false)
																		? (keyboardEvent.key === 'Enter' || keyboardEvent.keyCode === 13) && isCtrlPressed
																		: (keyboardEvent.key === 'Enter' || keyboardEvent.keyCode === 13) && !keyboardEvent.shiftKey;

																if (enterPressed) {
														keyboardEvent.preventDefault();
																	if (!sendDisabled && canSubmitMessage) {
																		submitComposer();
																	}
																}
															}
														}

												if (keyboardEvent.key === 'Escape') {
															console.log('Escape');
															atSelectedModel = undefined;
															selectedToolIds = [];

															webSearchEnabled = false;
															stableDiffusionEnabled = false;
															musicGenerationEnabled = false;
															videoGenerationEnabled = false;
														}
													}}
													on:paste={handleChatInputPaste}
												/>
											{/key}
										{/key}
									{/if}
								</div>
							</div>

							{#if isCompact}
								<div class="composer-compact-controls self-center flex items-center gap-1.5 shrink-0 pr-1">
									{#if showReasoningControl}
										<ReasoningDropdown {effortBased} ongoing={!!history?.currentId} level={reasoningLevel} bind:show={showThinkingDropdown} onLevelChange={changeReasoningLevel} position={viewportDropdown} />
									{/if}

									{@render usageIndicator()}
									{@render dictateButton()}
									{#if offerVoice}
										{@render voiceButton()}
									{:else}
									<Tooltip content={$i18n.t(responseInProgress ? 'Stop' : 'Send message')}>
										<button
											id="send-message-button"
											class="grid size-8 shrink-0 place-items-center {responseInProgress ? STOP_BUTTON_COLORS : (!sendDisabled && canSubmitMessage)
												? 'bg-black text-white hover:bg-gray-900 dark:bg-white dark:text-black dark:hover:bg-gray-100 '
											: 'text-white bg-gray-200 dark:text-gray-900 dark:bg-gray-700 disabled'} transition rounded-full p-0 self-center"
										type={responseInProgress ? 'button' : 'submit'}
										disabled={!responseInProgress && (sendDisabled || !canSubmitMessage)}
										aria-label={$i18n.t(responseInProgress ? 'Stop' : 'Send message')}
										on:click={() => { if (responseInProgress) stopResponse(); }}
										>
										{#if responseInProgress}
												<svg viewBox="0 0 24 24" fill="currentColor" class="composer-submit-glyph size-5" aria-hidden="true"><rect x="6.25" y="6.25" width="11.5" height="11.5" rx="1.15" /></svg>
										{:else}
											<svg
												xmlns="http://www.w3.org/2000/svg"
												viewBox="0 0 16 16"
												fill="currentColor"
												class="composer-submit-glyph block size-5"
											>
												<path
													fill-rule="evenodd"
													d="M8 14a.75.75 0 0 1-.75-.75V4.56L4.03 7.78a.75.75 0 0 1-1.06-1.06l4.5-4.5a.75.75 0 0 1 1.06 0l4.5 4.5a.75.75 0 0 1-1.06 1.06L8.75 4.56v8.69A.75.75 0 0 1 8 14Z"
													clip-rule="evenodd"
												/>
											</svg>
										{/if}
										</button>
									</Tooltip>
									{/if}
								</div>
							{/if}

							{#if !isCompact}
								<div
									class="message-input-actions flex justify-between mt-2 mb-2 mx-0.5 max-w-full {stableDiffusionEnabled &&
									stableDiffusionQuality === 'qwen_image_2s'
										? 'stable-image-actions'
										: ''} {stableDiffusionEnabled && stableDiffusionQuality === 'qwen_image_2s'
										? 'stable-image-actions-no-style'
										: ''}"
									dir="ltr"
								>
									<div
										class="message-input-actions-primary ml-1 self-end flex items-center flex-1 min-w-0 max-w-[80%] @container"
									>
										<div class="message-input-add-control shrink-0">
											<InputMenu
												above={Boolean(history?.currentId)}
												bind:files
												{mediaAttachmentPolicy}
												selectedModels={atSelectedModel ? [atSelectedModel.id] : selectedModels}
												{fileUploadCapableModels}
												uploadFilesHandler={() => {
													filesInputElement.click();
												}}
												{onUpload}
												onClose={async () => {
													await tick();
													const chatInput = document.getElementById('chat-input');
													chatInput?.focus();
												}}
												{showWebSearchButton}
												{showLearningButton}
												{showFileGenerationButton}
												{showStableDiffusionButton}
												{showMusicGenerationButton}
												{showVideoGenerationButton}
												bind:selectedToolIds
												bind:webSearchEnabled
												bind:deepSearchEnabled
												bind:learningEnabled
												bind:fileGenerationEnabled
												bind:stableDiffusionEnabled
												bind:musicGenerationEnabled
												bind:videoGenerationEnabled
												bind:model3dEnabled
												showModel3dButton={!!$config?.features?.enable_model3d_generation && $_user?.role === 'admin'}
												{onNativeIntegrationChange}
												onShowValves={(e) => {
													const { type, id } = e;
													selectedValvesItemId = id;
													showValvesModal = true;
												}}
											>
												<div
													id="input-menu-button"
													class="bg-transparent hover:bg-gray-100 text-gray-700 dark:text-white dark:hover:bg-gray-800 rounded-full size-8 flex justify-center items-center outline-hidden focus:outline-hidden"
												>
													<PlusAlt className="composer-add-icon size-5.5" />
												</div>
											</InputMenu>
										</div>

										<div class="message-input-active-controls ml-[calc(0.5rem_-_1px)] flex min-w-0 gap-1.5">
											{#if (selectedToolIds ?? []).length > 0}
												<Tooltip
													content={$i18n.t('{{COUNT}} Available Tools', {
														COUNT: (selectedToolIds ?? []).length
													})}
												>
													<button
														class="translate-y-[0.5px] px-2.5 py-[7px] flex gap-1 items-center text-gray-600 dark:text-gray-300 bg-gray-100 dark:bg-gray-800 hover:bg-gray-200 dark:hover:bg-gray-700 rounded-full self-center transition-colors"
														aria-label="Available Tools"
														type="button"
														on:click={() => {
															showTools = !showTools;
														}}
													>
														<Wrench className="size-4" strokeWidth="1.75" />

														<span class="chip-label text-sm">
															{(selectedToolIds ?? []).length}
														</span>
													</button>
												</Tooltip>
											{/if}

											{#if fileGenerationEnabled}
												<button type="button" data-file-generation-chip aria-label={$i18n.t('Files')} aria-pressed="true"
													class="group flex max-w-full items-center gap-1.5 overflow-hidden rounded-full bg-gray-100 px-2.5 py-[7px] text-[0.8125rem] text-gray-600 hover:bg-gray-200 dark:bg-gray-800 dark:text-gray-300 dark:hover:bg-gray-700"
													on:click|preventDefault={() => onNativeIntegrationChange(null)}>
													<EditFile className="size-4 shrink-0 group-hover:hidden" />
													<XMark className="hidden size-4 shrink-0 group-hover:block" />
													<span class="chip-label font-medium {activeChipTextClass}">{$i18n.t('Files')}</span>
												</button>
											{/if}
											{#if webSearchEnabled}
												<button
													on:click|preventDefault={() => (webSearchEnabled = !webSearchEnabled)}
													type="button"
													class="group py-[7px] px-2.5 flex gap-1.5 items-center text-[0.8125rem] rounded-full transition-colors duration-300 focus:outline-hidden max-w-full overflow-hidden text-gray-600 dark:text-gray-300 bg-gray-100 dark:bg-gray-800 hover:bg-gray-200 dark:hover:bg-gray-700"
												>
													<div class="relative size-4 shrink-0 flex items-center justify-center">
														<span class="group-hover:hidden flex items-center justify-center">
															<GlobeAlt className="size-4" strokeWidth="1.5" />
														</span>
														<span class="hidden group-hover:flex items-center justify-center">
															<XMark className="size-4" strokeWidth="1.75" />
														</span>
													</div>
													<span
														class="chip-label text-[0.8125rem] font-medium {activeChipTextClass}"
														>{$i18n.t('Busca')}</span
													>
												</button>
											{/if}

											{#if deepSearchEnabled}
												<button
													on:click|preventDefault={() => (deepSearchEnabled = !deepSearchEnabled)}
													type="button"
													class="group py-[7px] px-2.5 flex gap-1.5 items-center text-[0.8125rem] rounded-full transition-colors duration-300 focus:outline-hidden max-w-full overflow-hidden text-gray-600 dark:text-gray-300 bg-gray-100 dark:bg-gray-800 hover:bg-gray-200 dark:hover:bg-gray-700"
												>
													<div class="relative size-4 shrink-0 flex items-center justify-center">
														<span class="group-hover:hidden flex items-center justify-center">
															<ResearchIcon />
														</span>
														<span class="hidden group-hover:flex items-center justify-center">
															<XMark className="size-4" strokeWidth="1.75" />
														</span>
													</div>
													<span
														class="chip-label text-[0.8125rem] font-medium {activeChipTextClass}"
														>{$i18n.t('Deep Search')}</span
													>
												</button>
											{/if}

											{#if learningEnabled}
												<button
													aria-label={learningEnabled
														? $i18n.t('Disable guided learning')
														: $i18n.t('Enable guided learning')}
													aria-pressed={learningEnabled}
													on:click|preventDefault={() =>
														(learningEnabled = !learningEnabled)}
													type="button"
													class="group py-[7px] px-2.5 flex gap-1.5 items-center text-[0.8125rem] transition-colors duration-300 max-w-full overflow-hidden text-gray-600 dark:text-gray-300 bg-gray-100 dark:bg-gray-800 hover:bg-gray-200 dark:hover:bg-gray-700 {($settings?.highContrastMode ??
													false)
														? 'm-1'
														: 'focus:outline-hidden rounded-full'}"
												>
													<div class="relative size-4 shrink-0 flex items-center justify-center">
														<span class="group-hover:hidden flex items-center justify-center">
															<AcademicCap className="size-4" />
														</span>
														<span class="hidden group-hover:flex items-center justify-center">
															<XMark className="size-4" strokeWidth="1.75" />
														</span>
													</div>
													<span
														class="chip-label text-[0.8125rem] font-medium {activeChipTextClass}"
														>{$i18n.t('Learn')}</span
													>
												</button>
											{/if}

											{#if stableDiffusionEnabled}
												<button
													on:click|preventDefault={() =>
														(stableDiffusionEnabled = !stableDiffusionEnabled)}
													type="button"
													class="stable-image-toggle group py-[7px] px-2.5 flex gap-1.5 items-center text-[0.8125rem] rounded-full transition-colors duration-300 focus:outline-hidden max-w-full overflow-hidden text-gray-600 dark:text-gray-300 bg-gray-100 dark:bg-gray-800 hover:bg-gray-200 dark:hover:bg-gray-700"
												>
													<div class="relative size-4 shrink-0 flex items-center justify-center">
														<span class="group-hover:hidden flex items-center justify-center">
															<ImageIcon className="size-4" strokeWidth="1.5" />
														</span>
														<span class="hidden group-hover:flex items-center justify-center">
															<XMark className="size-4" strokeWidth="1.75" />
														</span>
													</div>
													<span
														class="chip-label text-[0.8125rem] font-medium {activeChipTextClass}"
														>{$i18n.t('Image')}</span
													>
												</button>
												<div class="image-quality-control shrink-0">
													<GenerationQualitySelector id="image-quality-dropdown-container" label="Image model" options={[{ id: 'qwen_image_2s', label: 'Neve Image 2' }, { id: 'qwen_image_2_1_official', label: 'Neve Image 2.6' }]} value={stableDiffusionQuality} bind:open={showImageQualityDropdown} ongoing={!!history?.currentId} position={viewportDropdown} closeOthers={closeComposerDropdowns} choose={(id) => selectImageModel(id as typeof stableDiffusionQuality)} />
												</div>
										{#if stableDiffusionQuality === 'qwen_image_2s' && !$mobile}
											<ImageModeSelector bind:options={stableDiffusionModeOptions} bind:show={showImageModeDropdown} {files} locked={responseInProgress} disabled={sendDisabled || uploadPending || pendingImageAttachments > 0} ongoing={!!history?.currentId} position={viewportDropdown} scroller={styleOptionsHorizontalScroller} onOpen={closeComposerDropdowns} />
										{/if}
												

										{#if !(stableDiffusionQuality === 'qwen_image_2s' && (hasImageAttachment || activeImageMode !== 'normal')) && !(stableDiffusionQuality === 'qwen_image_2_1_official' && hasImageAttachment)}
													<div
														class="image-resolution-control relative shrink-0"
														id="image-resolution-dropdown-container"
													>
														<button
															type="button"
															class="flex items-center gap-1 px-2 py-[7px] text-[0.8125rem] text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800 rounded-full"
															aria-label={$i18n.t('Image aspect ratio')}
															aria-expanded={showImageResolutionDropdown}
															on:click|preventDefault={() => {
																showImageQualityDropdown = false;
																showImageResolutionDropdown = !showImageResolutionDropdown;
															}}
														>
															<span>{stableDiffusionResolution}</span>
															<svg
																viewBox="0 0 20 20"
																fill="currentColor"
																class="size-3.5 transition-transform duration-150 {showImageResolutionDropdown
																	? ''
																	: 'rotate-180'}"
																aria-hidden="true"
																><path
																	fill-rule="evenodd"
																	d="M14.78 12.78a.75.75 0 0 1-1.06 0L10 9.06l-3.72 3.72a.75.75 0 0 1-1.06-1.06l4.25-4.25a.75.75 0 0 1 1.06 0l4.25 4.25a.75.75 0 0 1 0 1.06Z"
																	clip-rule="evenodd"
																/></svg
															>
														</button>
														{#if showImageResolutionDropdown}
															<div
																use:viewportDropdown
																class="fixed z-50 w-32 rounded-lg border border-gray-200 dark:border-gray-800 bg-white dark:bg-gray-850 shadow-md p-1 text-sm"
																transition:fly={{ y: history?.currentId ? 5 : -5, duration: 150 }}
															>
																{#each imageResolutionOptions as option}
																	<button
																		type="button"
																		class="grid w-full grid-cols-[1fr_16px] items-center gap-2 px-2 py-2 rounded-md text-left text-gray-700 dark:text-gray-200 hover:bg-gray-100 dark:hover:bg-gray-800"
																		on:click={() => selectImageResolution(option.id)}
																	>
																		<span class="grid grid-cols-[24px_1fr] items-center gap-2">
																			<span class="flex h-5 w-6 items-center justify-center"
																				><span
																					class="block border border-current rounded-[1px] {option.shape}"
																				></span></span
																			>
																			<span class="leading-5">{option.id}</span>
																		</span>
																		<span class="flex size-4 items-center justify-center"
																			>{#if stableDiffusionResolution === option.id}<CheckCircle
																					className="size-4"
																					strokeWidth="1.7"
																				/>{/if}</span
																		>
																	</button>
																{/each}
															</div>
														{/if}
													</div>
												{/if}
											{/if}

											{#if musicGenerationEnabled}
												<button
													on:click|preventDefault={() =>
														(musicGenerationEnabled = !musicGenerationEnabled)}
													type="button"
													class="group py-[7px] px-2.5 flex gap-1.5 items-center text-[0.8125rem] rounded-full transition-colors duration-300 focus:outline-hidden max-w-full overflow-hidden text-gray-600 dark:text-gray-300 bg-gray-100 dark:bg-gray-800 hover:bg-gray-200 dark:hover:bg-gray-700"
												>
													<div class="relative size-4 shrink-0 flex items-center justify-center">
														<span class="group-hover:hidden flex items-center justify-center">
															<MusicNote className="size-4" strokeWidth="1.5" />
														</span>
														<span class="hidden group-hover:flex items-center justify-center">
															<XMark className="size-4" strokeWidth="1.75" />
														</span>
													</div>
													<span
														class="chip-label text-[0.8125rem] font-medium {activeChipTextClass}"
														>{$i18n.t('Music')}</span
													>
												</button>
											{/if}

											{#if model3dEnabled}
												<button type="button" data-model3d-integration class="group flex items-center gap-1.5 rounded-full bg-gray-100 px-2.5 py-[7px] text-[0.8125rem] text-gray-600 hover:bg-gray-200 dark:bg-gray-800 dark:text-gray-300 dark:hover:bg-gray-700" on:click|preventDefault={() => onNativeIntegrationChange(null)}>
													<Cube className="size-4 group-hover:hidden" strokeWidth="1.5" />
													<XMark className="hidden size-4 group-hover:block" />
													<span class="chip-label whitespace-nowrap">{$i18n.t('Create 3D model')}</span>
												</button>
												<GenerationQualitySelector slider id="mesh-quality-dropdown-container" label="Generation quality" options={model3dProfiles} value={model3dQuality} bind:open={showMeshQualityDropdown} ongoing={!!history?.currentId} position={viewportDropdown} closeOthers={closeComposerDropdowns} choose={(id) => model3dQuality = setModel3dQualityPreference(id)} />
											{/if}
											{#if videoGenerationEnabled}
												<button
													data-video-integration
													on:click|preventDefault={() => {
														videoGenerationEnabled = false;
														onNativeIntegrationChange(null);
													}}
													type="button"
													class="group py-[7px] px-2.5 flex gap-1.5 items-center text-[0.8125rem] rounded-full transition-colors duration-300 focus:outline-hidden max-w-full overflow-hidden text-gray-600 dark:text-gray-300 bg-gray-100 dark:bg-gray-800 hover:bg-gray-200 dark:hover:bg-gray-700"
												>
													<div class="relative size-4 shrink-0 flex items-center justify-center">
														<span class="group-hover:hidden flex items-center justify-center">
															<Video className="size-4" strokeWidth="1.5" showPlay={false} />
														</span>
														<span class="hidden group-hover:flex items-center justify-center">
															<XMark className="size-4" strokeWidth="1.75" />
														</span>
													</div>
													<span
														class="chip-label text-[0.8125rem] font-medium {activeChipTextClass}"
														>{$i18n.t('Video')}</span
													>
												</button>


										<div id="video-mode-dropdown-container" class="relative shrink-0">
											<button
												type="button"
												bind:this={videoModeButton}
												class="flex items-center gap-1 rounded-full px-2 py-[7px] text-[0.8125rem] text-gray-600 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-gray-800"
												aria-label={$i18n.t('Video mode')}
												aria-haspopup="menu"
												aria-expanded={showVideoModeDropdown}
												on:click|preventDefault={() => showVideoModeDropdown ? (showVideoModeDropdown = false) : openVideoModeMenu()}
												on:keydown={(event) => { if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); void openVideoModeMenu(); } }}
											>
												<span>{videoEditorMode === 'edit' ? 'Neve Studio' : 'Neve Video'}</span>
												<svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true"
													class="size-3.5 shrink-0 transition-transform duration-150 {showVideoModeDropdown ? '' : 'rotate-180'}">
													<path fill-rule="evenodd" clip-rule="evenodd" d="M14.78 12.78a.75.75 0 0 1-1.06 0L10 9.06l-3.72 3.72a.75.75 0 0 1-1.06-1.06l4.25-4.25a.75.75 0 0 1 1.06 0l4.25 4.25a.75.75 0 0 1 0 1.06Z" />
												</svg>
											</button>
											{#if showVideoModeDropdown}
												<div bind:this={videoModeMenu} use:viewportDropdown role="menu" tabindex="-1" aria-label={$i18n.t('Video mode')}
													class="fixed z-50 w-44 rounded-lg border border-gray-200 dark:border-gray-800 bg-white dark:bg-gray-850 shadow-md p-1 text-sm"
													on:keydown={moveVideoModeFocus} in:fly={{ y: history?.currentId ? 5 : -5, duration: 150 }}>
													{#each videoModes as option}
														<button type="button" role="menuitemradio" aria-checked={videoEditorMode === option.id}
															class="flex w-full items-center justify-between rounded-md px-2 py-2 text-left text-gray-700 hover:bg-gray-100 focus-visible:bg-gray-100 dark:text-gray-200 dark:hover:bg-gray-800 dark:focus-visible:bg-gray-800"
															on:click={() => { videoEditorMode = option.id; showVideoModeDropdown = false; videoModeButton?.focus({ preventScroll: true }); }}>
															<span>{option.label}</span>
															{#if videoEditorMode === option.id}<CheckCircle className="size-4" strokeWidth="1.7" />{/if}
														</button>
													{/each}
												</div>
											{/if}
										</div>
										{#if videoEditorMode === 'generate' && !$mobile}
												<div class="relative shrink-0" id="video-resolution-dropdown-container">
												<VideoSettingsDropdown
													bind:resolution={videoGenerationResolution}
													bind:duration={videoGenerationDuration}
													bind:open={showVideoResolutionDropdown}
													ongoing={!!history?.currentId}
													positionDropdown={viewportDropdown}
													on:open={() => closeComposerDropdowns()}
												/>
												</div>
												{/if}

										{#if videoEditorMode === 'generate' && !hasImageAttachment}
													<div class="relative shrink-0" id="video-aspect-ratio-dropdown-container">
														<button
															type="button"
															class="flex items-center gap-1 px-2 py-[7px] text-[0.8125rem] text-gray-600 dark:text-gray-300 hover:bg-gray-100 dark:hover:bg-gray-800 rounded-full"
															aria-label={$i18n.t('Video aspect ratio')}
															aria-expanded={showVideoAspectRatioDropdown}
															on:click|preventDefault={() => {
																const open = !showVideoAspectRatioDropdown;
																closeComposerDropdowns();
																showVideoAspectRatioDropdown = open;
															}}
														>
															<span>{videoGenerationAspectRatio}</span>
															<svg
																viewBox="0 0 20 20"
																fill="currentColor"
																class="size-3.5 transition-transform duration-150 {showVideoAspectRatioDropdown
																	? ''
																	: 'rotate-180'}"
																aria-hidden="true"
																><path
																	fill-rule="evenodd"
																	d="M14.78 12.78a.75.75 0 0 1-1.06 0L10 9.06l-3.72 3.72a.75.75 0 0 1-1.06-1.06l4.25-4.25a.75.75 0 0 1 1.06 0l4.25 4.25a.75.75 0 0 1 0 1.06Z"
																	clip-rule="evenodd"
																/></svg
															>
														</button>
														{#if showVideoAspectRatioDropdown}
															<div
																use:viewportDropdown
																class="fixed z-50 w-32 rounded-lg border border-gray-200 dark:border-gray-800 bg-white dark:bg-gray-850 shadow-md p-1 text-sm"
																transition:fly={{ y: history?.currentId ? 5 : -5, duration: 150 }}
															>
																{#each videoAspectRatioOptions as option}
																	<button
																		type="button"
																		class="grid w-full grid-cols-[1fr_16px] items-center gap-2 px-2 py-2 rounded-md text-left text-gray-700 dark:text-gray-200 hover:bg-gray-100 dark:hover:bg-gray-800"
																		on:click={() => {
																			videoGenerationAspectRatio = option.id;
																			localStorage.setItem(
																				'neveai.videoAspectRatio',
																				videoGenerationAspectRatio
																			);
																			showVideoAspectRatioDropdown = false;
																		}}
																	>
																		<span class="grid grid-cols-[24px_1fr] items-center gap-2">
																			<span class="flex h-5 w-6 items-center justify-center"
																				><span
																					class="block border border-current rounded-[1px] {option.shape}"
																				></span></span
																			>
																			<span class="leading-5">{option.id}</span>
																		</span>
																		<span class="flex size-4 items-center justify-center"
																			>{#if videoGenerationAspectRatio === option.id}<CheckCircle
																					className="size-4"
																					strokeWidth="1.7"
																				/>{/if}</span
																		>
																	</button>
																{/each}
															</div>
														{/if}
													</div>
												{/if}
											{/if}
										</div>
									</div>
									<div
										class="message-input-actions-secondary self-end flex mr-1 shrink-0 gap-1.5"
									>
										{#if (selectedToolIds ?? []).length > 0 || ($terminalServers ?? []).some((s) => s.url)}
											<TerminalMenu bind:show={showTools} />
										{/if}
										{#if showReasoningControl}
											<ReasoningDropdown {effortBased} ongoing={!!history?.currentId} level={reasoningLevel} bind:show={showThinkingDropdown} onLevelChange={changeReasoningLevel} position={viewportDropdown} />
										{/if}
										{@render usageIndicator()}
										{@render dictateButton()}
										{#if offerVoice}
											{@render voiceButton()}
										{:else if responseInProgress}
											<Tooltip content={$i18n.t('Stop')}>
												<button
													id="send-message-button"
													aria-label={$i18n.t('Stop')}
													class="grid size-8 shrink-0 place-items-center rounded-full p-0 transition {STOP_BUTTON_COLORS}"
													type="button"
													on:click={() => {
														stopResponse();
													}}
												>
													<svg
														xmlns="http://www.w3.org/2000/svg"
														viewBox="0 0 24 24"
														fill="currentColor"
													class="composer-submit-glyph block size-5"
														aria-hidden="true"
													>
														<rect
															x="6.25"
															y="6.25"
															width="11.5"
															height="11.5"
															rx="1.15"
															fill="currentColor"
														/>
													</svg>
												</button>
											</Tooltip>
										{:else}
											<div class=" flex items-center">
												<Tooltip
													content={uploadPending
														? $i18n.t('Waiting for upload...')
														: $i18n.t('Send message')}
												>
													<button
														id="send-message-button"
														class="grid size-8 shrink-0 place-items-center p-0 {!sendDisabled &&
														canSubmitMessage
															? 'bg-black text-white hover:bg-gray-900 dark:bg-white dark:text-black dark:hover:bg-gray-100 '
															: 'text-white bg-gray-200 dark:text-gray-900 dark:bg-gray-700 disabled'} transition rounded-full self-center"
														type="submit"
													disabled={sendDisabled || !canSubmitMessage}
													>
														{#if uploadPending}
															<OrbitingSpheres className="size-5" />
														{:else}
															<svg
																xmlns="http://www.w3.org/2000/svg"
																viewBox="0 0 16 16"
																fill="currentColor"
														class="composer-submit-glyph block size-5"
															>
																<path
																	fill-rule="evenodd"
																	d="M8 14a.75.75 0 0 1-.75-.75V4.56L4.03 7.78a.75.75 0 0 1-1.06-1.06l4.5-4.5a.75.75 0 0 1 1.06 0l4.5 4.5a.75.75 0 0 1-1.06 1.06L8.75 4.56v8.69A.75.75 0 0 1 8 14Z"
																	clip-rule="evenodd"
																/>
															</svg>
														{/if}
													</button>
												</Tooltip>
											</div>
										{/if}
									</div>
								</div>
							{/if}

							
						</div>
						{#if dictation}
							<ComposerDictation compact={dictation.compact} composer={composerSurface} recorder={dictation.recorder} onClose={finishDictation} />
						{/if}
					</form>
				</div>
			</div>
		</div>
	</div>
{/if}

<style>
	#message-input-container:focus { outline: none; }
	#message-input-container.composer-dictating { border-color: rgb(0 0 0 / 18%); }
	:global(.dark) #message-input-container.composer-dictating { border-color: rgb(255 255 255 / 18%); }
	#message-input-container.composer-dictating :global(*) { visibility: hidden !important; }
	#message-input-container.composer-dictating-expanded {
		height: 98px !important;
		min-height: 0 !important;
		overflow: clip;
		transition: none;
	}
	@media (max-width: 767px) {
		.composer-dictate-button { width: 38px; height: 38px; }
	}

	.chat-input-scroll { overscroll-behavior-y: contain; overflow-anchor: none; }
	:global(#message-input-container.flex-col) > .composer-editor { padding-inline-end: 0.375rem; }
	.composer-editor:global(.composer-text-scrolled) .chat-input-scroll {
		/* Fade into the actual composer surface without tinting it or masking the scrollbar. */
		mask-image: linear-gradient(to bottom, transparent, #000 14px), linear-gradient(#000, #000);
		mask-size: calc(100% - 0.45rem) 100%, 0.45rem 100%;
		mask-position: left top, right top;
		mask-repeat: no-repeat;
	}
	:global(#send-message-button) {
		display: flex;
		align-items: center;
		justify-content: center;
		flex: 0 0 36px;
		width: 36px;
		height: 36px;
		min-width: 36px;
		min-height: 36px;
		padding: 0;
		border-radius: 50%;
		box-sizing: border-box;
		aspect-ratio: 1;
		line-height: 1;
	}
	:global(#send-message-button > svg) { display: block; flex-shrink: 0; width: 20px; height: 20px; }
	:global(#send-message-button > .composer-submit-glyph) {
		translate: none;
		transform: none;
		transform-origin: center;
		margin: 0;
	}
	.message-input-active-controls :global(button.group:not(:hover)),
	.message-input-active-controls :global(button[aria-label='Available Tools']:not(:hover)) {
		background-color: transparent;
	}
	:global(html:not(.dark)) .message-input-active-controls :global(button.bg-gray-100:not(:hover)) {
		background-color: transparent;
	}
	.message-input-active-controls :global(button.bg-gray-100) {
		padding-right: 0.75rem;
	}
	:global(.dark) .message-input-active-controls :global(button.bg-gray-100) {
		color: var(--color-gray-200, #e5e7eb);
	}
	@media (min-width: 768px) {
		.message-input-actions { height: 36px; align-items: center; }
		.message-input-active-controls { height: 36px; align-items: center; }
		.composer-compact-add { display: flex; align-items: center; height: 36px; }
		:global(#message-input-container.flex-row > :has(#input-menu-button)) {
			margin-inline-start: 0.375rem;
		}
		.composer-compact-controls { padding-right: 0.375rem; }
	}

	.stable-image-toggle {
		flex-shrink: 0;
		white-space: nowrap;
	}
	.stable-image-toggle .chip-label {
		white-space: nowrap;
	}
	.message-input-actions:has(.image-quality-control, [data-video-integration]) .message-input-actions-primary {
		max-width: none;
	}
	.message-input-actions:has(.image-quality-control, [data-video-integration]) .message-input-active-controls {
		overflow-x: auto;
		overscroll-behavior-x: contain;
		scrollbar-width: none;
	}
	.message-input-actions:has(.image-quality-control, [data-video-integration]) .message-input-active-controls::-webkit-scrollbar { display: none; }
	.message-input-actions:has(.image-quality-control, [data-video-integration]) .message-input-active-controls > button { flex-shrink: 0; }
	.message-input-actions:has(.image-quality-control, [data-video-integration]) .message-input-active-controls > div > button { white-space: nowrap; }
	:global(#input-menu-button),
	:global(.composer-more-trigger) {
		display: flex;
		align-items: center;
		justify-content: center;
		flex: 0 0 36px;
		width: 36px;
		height: 36px;
		min-width: 36px;
		min-height: 36px;
		box-sizing: border-box;
		line-height: 1;
		padding: 0;
	}
	:global(.composer-add-icon) {
		display: block;
		flex: none;
		width: 22px;
		height: 22px;
		translate: none;
		transform: none;
		margin: 0;
	}
	.message-input-actions-primary, .message-input-actions-secondary { align-self: center; align-items: center; }
	.message-input-add-control { display: flex; align-items: center; }
	.message-input-active-controls > button { translate: none; }
	@media (max-width: 767px) {
		:global(#message-input-container) {
			padding-inline: 0.5rem;
			border-radius: 1.375rem;
			box-shadow: 0 6px 20px rgb(0 0 0 / 10%);
		}
		:global(#message-input-container > .composer-editor) { padding-inline: 0.375rem; }
		:global(#message-input-container.flex-col) > .composer-editor { padding-inline-end: 0.125rem; }
		:global(#input-menu-button), :global(.composer-more-trigger), :global(#send-message-button) { flex-basis: 38px; width: 38px; height: 38px; min-width: 38px; min-height: 38px; }
		:global(.composer-add-icon) { translate: none; transform: none; }
		:global(#input-menu-button) { flex: none; }
		:global(#message-input-container.flex-row) {
			display: flex;
			align-items: center;
			align-content: end;
			border-radius: 1.5rem;
		}
		:global(#message-input-container.flex-row > .composer-editor) {
			padding: 0 0.375rem;
		}
		:global(#message-input-container.flex-row > :has(#input-menu-button)) {
			grid-column: 1;
			grid-row: 2;
		}
		.composer-compact-controls {
			grid-column: 2;
			grid-row: 2;
			justify-content: flex-end;
			min-width: 0;
			gap: 0.375rem;
			padding-right: 0;
			align-items: center;
		}
		:global(#thinking-dropdown-container > button) {
			box-sizing: border-box;
			width: 38px;
			height: 38px;
			min-width: 38px;
			max-width: 38px;
			min-height: 38px;
			max-height: 38px;
			font-size: 0.75rem;
			white-space: nowrap;
			padding: 0;
		}
		:global(#chat-input) { font-size: 16px; }
		.chat-input-scroll { max-height: min(12rem, 35dvh); }
		.message-input-actions {
			display: grid;
			grid-template-columns: 38px minmax(38px, 1fr) minmax(0, max-content);
			column-gap: 0.25rem;
			align-items: center;
			margin-inline: 0;
		}
		.message-input-actions .message-input-actions-primary,
		.stable-image-actions .message-input-actions-primary { display: contents; }
		.message-input-actions:not(:has(.message-input-active-controls > *)) {
			grid-template-columns: 38px minmax(0, 1fr);
		}
		.message-input-actions:not(:has(.message-input-active-controls > *)) .message-input-actions-secondary {
			grid-column: 2;
		}
		.message-input-actions .message-input-active-controls,
		.stable-image-actions .message-input-active-controls {
			display: flex;
			grid-column: 2;
			grid-row: 1;
			margin-left: -3px;
			gap: 0.25rem;
			flex-wrap: nowrap;
			align-items: center;
			overflow-x: auto;
			overscroll-behavior-x: contain;
			scrollbar-width: none;
		}
		.message-input-actions .message-input-active-controls::-webkit-scrollbar { display: none; }
		.message-input-actions .message-input-add-control { grid-column: 1; grid-row: 1; align-self: center; }
		.message-input-actions .message-input-add-control { display: flex; align-items: center; }
		.message-input-actions .message-input-active-controls > button { translate: none; }
		.message-input-actions-secondary { grid-column: 3; grid-row: 1; justify-self: end; align-self: center; margin-right: 0.25rem; align-items: center; min-width: 0; max-width: 100%; }
		.message-input-actions-secondary :global(#thinking-dropdown-container) { min-width: 38px; flex: 0 0 38px; }
		.message-input-actions-secondary :global(#thinking-dropdown-container > button) { min-width: 38px; max-width: 38px; }
		.message-input-actions-secondary :global(#thinking-dropdown-container > button > span:not([data-acceleration-icon])) { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
		.message-input-actions-secondary :global(#thinking-dropdown-container > button > svg) { flex-shrink: 0; }
		.message-input-actions-secondary > :global(div:has(> #send-message-button)),
		.composer-compact-controls > :global(div:has(> #send-message-button)) { flex-shrink: 0; }
		:global(#send-message-button) { align-self: center; }
		:global(.chat-composer-overlay) { padding-bottom: max(0.5rem, env(safe-area-inset-bottom, 0px)); }
		.message-input-actions .message-input-active-controls .chip-label {
			display: block;
			position: absolute;
			width: 1px;
			height: 1px;
			padding: 0;
			overflow: hidden;
			clip-path: inset(50%);
			white-space: nowrap;
		}
		.message-input-actions .message-input-active-controls :global(button.bg-gray-100) {
			position: relative;
			flex: 0 0 36px;
			width: 36px;
			min-width: 36px;
			max-width: none;
			height: 36px;
			padding: 0;
			gap: 0;
			justify-content: center;
		}
		.message-input-active-controls button { min-height: 38px; white-space: nowrap; }
		.message-input-actions:has(#video-mode-dropdown-container) .message-input-active-controls {
			flex-wrap: wrap;
			overflow: visible;
			row-gap: 0;
		}
		.message-input-actions:has(#video-mode-dropdown-container) .message-input-add-control {
			align-self: start;
		}
		.message-input-actions:has(#video-mode-dropdown-container) .message-input-actions-secondary {
			align-self: end;
		}
		:global([data-composer-root] button.invisible) { visibility: visible; }
		.stable-image-actions .image-quality-control { flex: 0 0 auto; }
		.stable-image-actions .image-resolution-control { flex: 0 0 auto; }
		.message-input-active-controls .image-quality-control,
		.message-input-active-controls .image-resolution-control { flex: 0 0 auto; }
		.message-input-actions .message-input-active-controls > div > button {
			width: max-content;
			max-width: none;
			padding-inline: 0.5rem;
		}
		.image-quality-control { min-width: 0; }
		.image-quality-control > button { max-width: 100%; }
		.image-quality-control > button > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
		.image-quality-control svg { flex-shrink: 0; }
		:global([data-token-usage-trigger]) { flex-shrink: 0; white-space: nowrap; min-height: 40px; }
		:global([data-token-usage-trigger] > div:first-child) { align-items: center; }
		:global([data-token-usage-trigger] > div:first-child > svg) { width: 20px; height: 20px; }
		:global([data-token-usage-trigger] > div:first-child > span) { font-size: 12px; }
	}
	@media (max-width: 380px) {
		:global(#message-input-container:has([data-token-usage-trigger]) .reasoning-mode-name) { display: none; }
	}

	.chat-input-scroll::-webkit-scrollbar-track {
		margin-top: 0.625rem;
		margin-bottom: 0.625rem;
	}
	.chat-input-scroll::-webkit-scrollbar-corner { background: transparent; }

</style>
