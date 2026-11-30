import { writable } from 'svelte/store';
import { getUsageContextWindow, getUsageTotalTokens } from './chatUsage';

type Reading = { chat: string; message: string; model: string; tokens: number; capacity: number; lastShared: number };
type Stream = { reading: Reading; peers: Map<string, number>; observed: number };

function observe(stream: Stream, peerKey: string, tokens: number) {
	const previous = stream.peers.get(peerKey) ?? 0;
	if (tokens <= previous) return;
	stream.peers.set(peerKey, tokens);
	stream.observed += tokens - previous;
	if (stream.observed > stream.reading.lastShared) stream.reading = {...stream.reading, lastShared: stream.observed};
}

// Keep only numeric readings, not messages. Coalesce all concurrent streams into one UI update.
export function createLiveTokenUsage() {
	const replies = new Map<string, Stream>();
	const store = writable<Reading[]>([]);
	let timer: ReturnType<typeof setTimeout> | undefined;
	function publish() {
		clearTimeout(timer);
		timer = undefined;
		store.set(Array.from(replies.values(), stream => stream.reading));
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
			const peer = replies.get(key);
			if (peer) {
				replies.delete(key);
				const count = Math.max(getUsageTotalTokens(data?.usage), peer.reading.tokens);
				for (const reply of replies.values()) {
					if (reply.reading.model === peer.reading.model && reply.reading.chat !== peer.reading.chat) observe(reply, key, count);
				}
				publish();
			}
			return;
		}
		const tokens = getUsageTotalTokens(data.usage);
		const capacity = getUsageContextWindow(data.usage);
		if (!capacity || !tokens) return;
		const previous = replies.get(key);
		const isNew = !previous || previous.reading.model !== data.model;
		const lastShared = Math.max(Number(data.usage.last_shared_tokens) || 0, isNew ? 0 : previous.reading.lastShared);
		const reading = {chat:event.chat_id,message:event.message_id,model:data.model,tokens,capacity,lastShared};
		const stream = isNew ? {reading, peers:new Map<string, number>(), observed:0} : previous;
		stream.reading = reading;
		replies.set(key, stream);
		for (const [peerKey, peer] of replies) {
			if (peer.reading.model !== reading.model || peer.reading.chat === reading.chat) continue;
			observe(stream, peerKey, peer.reading.tokens);
			observe(peer, key, reading.tokens);
		}
		if (isNew) publish();
		else timer ??= setTimeout(publish, 500);
	}
	return {subscribe:store.subscribe, capture, clear() { replies.clear(); publish(); }};
}

export const liveTokenUsage = createLiveTokenUsage();

export function sharedTokenUsage(readings: Reading[], model: string, chat: string, message: string) {
	let own = 0, others = 0, capacity = 0, lastShared = 0;
	for (const reading of readings) {
		if (reading.model !== model) continue;
		capacity = reading.capacity;
		if (reading.chat !== chat) others += reading.tokens;
		else if (reading.message === message) {
			own = reading.tokens;
			lastShared = reading.lastShared;
		}
	}
	return others || lastShared ? {own, others, capacity, lastShared} : null;
}
