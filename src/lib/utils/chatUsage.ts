export const isWaitingForHardware = (message: any): boolean => {
	const status = message?.statusHistory?.at(-1);
	return !message?.done && !message?.error && status?.action === 'hardware_wait' && status.done === false;
};

const isVisualMediaResponse = (message: any, history: any): boolean => {
	if (message?.token_usage_eligible === false) return true;
	if (message?.video_generation_features?.video_generation === true) return true;
	if (message?.statusHistory?.some((status: any) =>
		status?.action === 'stable_diffusion' || status?.action === 'video_generation')) return true;
	const parent = history?.messages?.[message?.parentId];
	return parent?.video_generation_features?.video_generation === true;
};

const findUsageMessageId = (history: any, accepts: (message: any) => boolean) => {
	let id = history?.currentId;
	const visited = new Set<string>();
	while (id && !visited.has(id)) {
		visited.add(id);
		const message = history?.messages?.[id];
		if (message?.role === 'assistant' && message.usage && !isVisualMediaResponse(message, history) && accepts(message)) return id;
		id = message?.parentId;
	}
	return null;
};

export const getLastChatUsage = (history: any) => history?.messages?.[findUsageMessageId(history, message =>
	message.done || ['prompt_tokens', 'input_tokens', 'prompt_n', 'completion_tokens',
		'output_tokens', 'predicted_n', 'total_tokens'].some(key => message.usage[key] != null))]?.usage ?? null;

export const getMeterMessageId = (history: any) => findUsageMessageId(history, ({usage}) =>
	getUsagePromptTokens(usage) > 0 || (getUsageTokensPerSecond(usage) ?? 0) > 0);

export const getUsageContextWindow = (usage: any): number | null => {
	const value = Number(usage?.context_window);
	return Number.isFinite(value) && value > 0 ? value : null;
};

export function getRuntimeMeterWindow(event: import('$lib/apis/llamacpp').LocalModelRuntimeEventDetail | null, modelId: string | null, filename?: string) {
	if (!event || !modelId || event.action !== 'load' || event.phase === 'error') return null;
	const loadedId = event.modelId ?? event.result?.id;
	const knownFile = filename ?? `${modelId.replace(/^local\//, '')}.gguf`;
	if (loadedId != null ? loadedId !== modelId : event.filename?.toLowerCase() !== knownFile.toLowerCase()) return null;
	return getUsageContextWindow({context_window: event.phase === 'start' ? event.contextWindow : event.result?.n_ctx});
}

export const getChatContextWindow = (history: any): number | null => {
	let id = history?.currentId;
	const visited = new Set<string>();
	while (id && !visited.has(id)) {
		visited.add(id);
		const message = history?.messages?.[id];
		if (message?.role === 'assistant' && !isVisualMediaResponse(message, history)) {
			const context = getUsageContextWindow(message.usage) ?? getUsageContextWindow(message);
			if (context !== null) return context;
		}
		id = message?.parentId;
	}
	return null;
};

const tokenCount = (...values: unknown[]): number | null => {
	for (const value of values) {
		if (value === null || value === undefined || value === '') continue;
		const count = Number(value);
		if (Number.isFinite(count) && count >= 0) return count;
	}
	return null;
};

export const getUsagePromptTokens = (usage: any): number => {
	// Native llama.cpp timings count only freshly evaluated input in prompt_n.
	// OpenAI/Responses counts already include their cached prefix.
	return tokenCount(usage?.prompt_tokens, usage?.input_tokens) ??
		((tokenCount(usage?.prompt_n) ?? 0) + (tokenCount(usage?.cache_n) ?? 0));
};

export const getUsageTotalTokens = (usage: any): number => {
	const input = getUsagePromptTokens(usage);
	const output = tokenCount(usage?.completion_tokens, usage?.output_tokens, usage?.predicted_n) ?? 0;
	const total = tokenCount(usage?.total_tokens);
	// Some providers send zero as an empty aggregate while retaining actual component counts.
	return total !== null && total > 0 ? total : input + output;
};

// Prefill telemetry starts after routing and may be absent on cached turns,
// after reopening a chat or when the history contains a pasted file.
export function isCheckingChatContext(message: any, history: any): boolean {
	if (message.done || message.error || message.generationInterrupted || message.content?.trim() ||
		isWaitingForHardware(message) || isVisualMediaResponse(message, history)) return false;
	const last = message.statusHistory?.at(-1);
	if (last?.action === 'context_check' && last.done === false) return true;
	const parent = history?.messages?.[message.parentId];
	if (!parent?.parentId || parent.composerIntegration?.native || parent.composerIntegration?.tools?.length ||
		parent.standalone_media_features || message.artifact_edit || message.model?.startsWith('neve-media/')) return false;
	// Only use the previous answer on this branch, never a sibling or another chat.
	const previous = history.messages[parent.parentId];
	if (previous?.role !== 'assistant' || isVisualMediaResponse(previous, history)) return false;
	const tokens = getUsageTotalTokens(previous.usage);
	return tokens >= 2048 || (!tokens && previous.content?.length >= 8192);
}

const speedNumber = (value: unknown): number | null => {
	if (typeof value !== 'number' && typeof value !== 'string') return null;
	if (typeof value === 'string' && !value.trim()) return null;
	const number = typeof value === 'string' ? Number(value.replace(',', '.')) : value;
	return Number.isFinite(number) && number >= 0 ? number : null;
};

// Reject impossible readings, including ones already normalized by an older backend.
const validSpeed = (value: number | null): value is number =>
	value !== null && value > 0 && value <= 100_000;

const speedFromTiming = (tokens: number | null, milliseconds: number | null): number | null => {
	// llama.cpp can emit 0.001 ms before it has measured generation time.
	if (tokens === null || milliseconds === null || milliseconds < 1) return null;
	const rate = tokens / (milliseconds / 1000);
	return validSpeed(rate) ? rate : null;
};

export const getUsageTokensPerSecond = (usage: any): number | null => {
	if (!usage) return null;
	for (const key of [
		'tokens_per_second', 'output_tokens_per_second', 'completion_tokens_per_second',
		'response_tokens_per_second', 'response_token/s', 'tokens/s',
		'predicted_per_second', 'eval_per_second'
	]) {
		const value = speedNumber(usage[key]);
		if (validSpeed(value)) return value;
	}
	const output = speedNumber(
		usage.output_tokens ?? usage.completion_tokens ?? usage.eval_count ?? usage.predicted_n
	);
	const nanoseconds = speedNumber(usage.eval_duration);
	return speedFromTiming(speedNumber(usage.eval_count) ?? output, nanoseconds === null ? null : nanoseconds / 1_000_000) ??
		speedFromTiming(speedNumber(usage.predicted_n) ?? output, speedNumber(usage.predicted_ms));
};

export const formatUsageTokensPerSecond = (value: number | null): string | null =>
	validSpeed(value)
		? (value < 0.5 ? '<1' : value.toFixed(0)) : null;

export function carryUsageSpeed(previous: any, current: any) {
	if (!current || (getUsageTokensPerSecond(current) ?? 0) > 0) return current;
	const speed = getUsageTokensPerSecond(previous);
	return speed !== null && speed > 0
		? { ...current, tokens_per_second: speed } : current;
}

export const getChatUsageDetails = (history: any, lastUsage: any) => {
	const speed = formatUsageTokensPerSecond(getUsageTokensPerSecond(lastUsage));
	// A new reply can report its input before it has measured output speed.
	const previousSpeedId = speed === null ? findUsageMessageId(history, ({ usage }) =>
		(getUsageTokensPerSecond(usage) ?? 0) > 0) : null;
	return {
		input: getUsagePromptTokens(lastUsage),
		speed: speed ?? formatUsageTokensPerSecond(getUsageTokensPerSecond(history?.messages?.[previousSpeedId]?.usage))
	};
};
