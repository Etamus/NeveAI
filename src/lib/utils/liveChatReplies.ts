import { carryUsageSpeed } from './chatUsage';

// Socket completions contain cumulative text, whereas the DB normally only saves
// the finished reply. Keep one checkpoint per in-flight reply across SPA navigation.
type Reply = {
	chatId: string; updated: number; done: boolean; content?: string;
	output?: unknown; usage?: unknown; finish_reason?: string; generationInterrupted?: boolean;
};
const replies = new Map<string, Reply>();
let recentView: {chatId: string; history: any; models: string[]; title: string} | null = null;
let viewExpiry: ReturnType<typeof setTimeout>;

export function rememberLiveView(chatId: string, history: any, models: string[], title: string) {
	clearTimeout(viewExpiry);
	recentView = {chatId, history, models, title};
	// Borrow the existing history, without serializing a second copy or keeping a cache of chats.
	viewExpiry = setTimeout(() => { recentView = null; }, 60000);
}

export function takeLiveView(id: string) {
	if (recentView?.chatId !== id) return null;
	const view = recentView;
	clearTimeout(viewExpiry);
	recentView = null;
	return view;
}

export function clearLiveReplies() {
	replies.clear();
	clearTimeout(viewExpiry);
	recentView = null;
}

export function captureLiveReply(event: any) {
	const { chat_id: chatId, message_id: id } = event ?? {};
	const { type } = event?.data ?? {};
	const data = event?.data?.data ?? {};
	if (!id || !chatId || chatId.startsWith('local:')) return;
	if (type !== 'chat:completion' && type !== 'chat:tasks:cancel') return;
	const old = replies.get(id);
	const done = data.done === true || type === 'chat:tasks:cancel';
	if (typeof data.content !== 'string' && !data.usage && !done && old?.chatId !== chatId) return;
	let next = {chatId} as Reply;
	if (old?.chatId === chatId) {
		if (!old.done) next = old;
		else if (done) next = {...old};
	}
	next.updated = performance.now();
	next.done = done;
	if (typeof data.content === 'string') next.content = data.content;
	if (data.output) next.output = data.output;
	if (data.usage) next.usage = carryUsageSpeed(next.usage, data.usage);
	if (data.finish_reason) next.finish_reason = data.finish_reason;
	if (type === 'chat:tasks:cancel' && data.interrupted) next.generationInterrupted = true;
	replies.delete(id);
	replies.set(id, next);
	if (replies.size > 16) replies.delete(replies.keys().next().value!);
	if (next.done) setTimeout(() => { if (replies.get(id) === next) replies.delete(id); }, 30000);
}

export function liveReply(chatId: string, id: string) {
	const reply = replies.get(id);
	if (reply?.chatId !== chatId) return;
	if (reply.done && performance.now() - reply.updated > 30000) {
		replies.delete(id);
		return;
	}
	return reply;
}

export function restoreLiveReply(chatId: string, message: any, readStarted: number) {
	if (message.role !== 'assistant' || message.generationInterrupted) return;
	const reply = liveReply(chatId, message.id);
	if (!reply) return;
	// A completed, persisted message wins over a stale checkpoint (e.g. a manual edit).
	if (message.done && message.content && reply.updated < readStarted) return;
	if (!reply.done && reply.content !== undefined && message.content?.length > reply.content.length && message.content.startsWith(reply.content) &&
		reply.updated < readStarted) return;
	const {chatId: _, updated, ...patch} = reply;
	if (patch.usage) patch.usage = carryUsageSpeed(message.usage, patch.usage);
	Object.assign(message, patch);
}

// "files" adds attachments; "chat:message:files" publishes a complete snapshot.
type FileUpdate = { replace: boolean; files: any[] };
export function mergeReplyFiles(previous: any[] = [], update: FileUpdate) {
	if (update.replace) return update.files;
	const seen = new Set();
	return [...update.files, ...(previous ?? [])].filter(file => {
		const key = file?.id ?? file?.url ?? file;
		if (seen.has(key)) return false;
		seen.add(key);
		return true;
	});
}

export function recordReplyFiles(buffer: Map<string, FileUpdate>, id: string, update: FileUpdate) {
	const earlier = buffer.get(id);
	buffer.set(id, {
		replace: update.replace || earlier?.replace === true,
		files: mergeReplyFiles(earlier?.files, update)
	});
}

export function hasPendingPeer(history: any, reply = history?.messages?.[history.currentId]) {
	return (history?.messages?.[reply?.parentId]?.childrenIds ?? []).some((id: string) => {
		const peer = history.messages[id];
		return peer?.role === 'assistant' && peer.done === false;
	});
}
