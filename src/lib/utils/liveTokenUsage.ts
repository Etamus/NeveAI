import { writable } from 'svelte/store';
import { getUsageContextWindow, getUsageTotalTokens } from './chatUsage';

type Reading = { chat: string; message: string; model: string; tokens: number; capacity: number };

// Keep only numeric readings, not messages. Coalesce all concurrent streams into one UI update.
export function createLiveTokenUsage() {
	const replies = new Map<string, Reading>();
	const store = writable<Reading[]>([]);
	let timer: ReturnType<typeof setTimeout> | undefined;
	function publish() {
		clearTimeout(timer);
		timer = undefined;
		store.set(Array.from(replies.values()));
	}
	function capture(event: any, allowReading = true) {
		const {type, data} = event?.data ?? {};
		const end = (type === 'chat:completion' && data?.done) || type === 'chat:tasks:cancel' ||
			type === 'chat:message:error' || (type === 'chat:active' && data?.active === false);
		if (!end && (!allowReading || type !== 'chat:completion' || !data?.usage ||
			typeof data.model !== 'string' || !data.model.startsWith('local/'))) return;
		if (!event.chat_id || !event.message_id) return;
		const key = JSON.stringify([event.chat_id,event.message_id]);
		if (end) {
			if (replies.delete(key)) publish();
			return;
		}
		const tokens = getUsageTotalTokens(data.usage);
		const capacity = getUsageContextWindow(data.usage);
		if (!capacity || !tokens || tokens > capacity) return;
		const previous = replies.get(key);
		const isNew = !previous || previous.model !== data.model || previous.capacity !== capacity;
		replies.set(key, {chat:event.chat_id,message:event.message_id,model:data.model,tokens,capacity});
		if (isNew) publish();
		else timer ??= setTimeout(publish, 500);
	}
	return {subscribe:store.subscribe, capture, clear() { replies.clear(); publish(); }};
}

export const liveTokenUsage = createLiveTokenUsage();

export function sharedTokenUsage(readings: Reading[], model: string, chat: string, message: string, window?: number | null) {
	let own = 0, others = 0;
	// A saved turn can use a preset ID while llama.cpp reports its runtime model ID.
	const current = readings.find(r => r.chat === chat && r.message === message);
	const runtimeModel = current?.model ?? model;
	const capacity = current?.capacity ?? (window || readings.find(r => r.model === runtimeModel)?.capacity);
	for (const reading of readings) {
		if (reading.model !== runtimeModel || reading.capacity !== capacity) continue;
		if (reading.chat !== chat) others += reading.tokens;
		else if (reading.message === message) {
			own = reading.tokens;
		}
	}
	return others ? {own, others, capacity} : null;
}
