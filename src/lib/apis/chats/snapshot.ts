import { NEVEAI_API_BASE_URL } from '$lib/constants';
import { getTimeRange } from '$lib/utils';
import { getSidebarChatSort, sortSidebarChats } from '$lib/utils/sidebarChatSort';

type Snapshot = { history: { currentId: string | null; messages: Record<string, any> }; [key: string]: any };
type Summary = { id: string; title: string; updated_at: number; created_at: number };
type Receipt = Summary & { archived: boolean; pinned: boolean | null; folder_id: string | null };
const hasSummary = (row: Partial<Summary>) => typeof row.title === 'string' &&
	Number.isFinite(row.updated_at) && Number.isFinite(row.created_at);

const writes = new Map<string, Promise<void>>();
let legacySnapshotRoute = false;
export const pendingChatWrite = (id: string) => writes.get(id);
export let sidebarWriteRevision = 0;

// Shared across component remounts. Only writes for the same chat wait for each other.
export function orderedChatWrite<T>(id: string, write: () => Promise<T>): Promise<T> {
	const previous = writes.get(id);
	const result = previous ? previous.then(write) : write();
	const settled = result.then(() => {}, () => {});
	writes.set(id, settled);
	void settled.then(() => {
		if (writes.get(id) === settled) writes.delete(id);
	});
	return result;
}

export const postChatBody = (token: string, path: string, body: string) =>
	fetch(`${NEVEAI_API_BASE_URL}/chats/${path}`, {
		method: 'POST',
		headers: {
			Accept: 'application/json', 'Content-Type': 'application/json',
			...(token && { authorization: `Bearer ${token}` })
		},
		body
	});

function legacyBody({ chat, folder_id, message_ids }: { chat: Snapshot; folder_id?: string | null; message_ids?: string[] }) {
	let linear = chat.messages;
	if (!('messages' in chat)) {
		const nodes = chat.history.messages;
		if (message_ids) linear = message_ids.map(id => nodes[id]);
		else {
			const messages = [], seen = new Set<string>();
			let id = chat.history.currentId;
			while (id != null && Object.hasOwn(nodes, id)) {
				if (seen.has(id)) throw new Error('Invalid ancestry in chat snapshot');
				seen.add(id);
				messages.push(nodes[id]);
				id = nodes[id].parentId;
			}
			linear = messages.reverse();
		}
	}
	return JSON.stringify({ chat: { ...chat, messages: linear }, folder_id });
}

export async function saveChatSnapshot(
	token: string, id: string | null, chat: Snapshot, folderId?: string | null, messages?: any[]
): Promise<Receipt> {
	// Completion filters can return a different projection, including modified message bodies.
	const byId = messages?.every(m => typeof m?.id === 'string' && chat.history.messages[m.id] === m);
	const form = {
		chat: messages && !byId ? { ...chat, messages } : chat,
		message_ids: byId ? messages?.map(m => m.id) : undefined,
		folder_id: folderId
	};
	const legacy = legacySnapshotRoute;
	const body = legacy ? legacyBody(form) : JSON.stringify(form);
	const path = id === null ? 'new' : encodeURIComponent(id);
	const write = async () => {
		let res: Response | undefined;
		if (!legacySnapshotRoute) {
			res = await postChatBody(token, `${path}/snapshot`, body);
			if (!res.ok) {
				const error = await res.json();
				// Cache only FastAPI's missing-route replies until reload, never a save error.
				if (!((res.status === 404 && error?.detail === 'Not Found') ||
					(res.status === 405 && error?.detail === 'Method Not Allowed'))) throw error;
				legacySnapshotRoute = true;
			}
		}
		const useLegacy = !res?.ok;
		if (useLegacy) {
			res = await postChatBody(token, path, legacy ? body : legacyBody(JSON.parse(body)));
			if (!res.ok) throw await res.json();
		}
		const saved = await res.json();
		if (typeof saved?.id !== 'string' || !saved.id || (id !== null && id !== saved.id) ||
			(!useLegacy && !hasSummary(saved))) throw new Error('Invalid chat save receipt');
		sidebarWriteRevision++;
		const { title, updated_at, created_at, archived, pinned, folder_id } = saved;
		return { id: saved.id, title, updated_at, created_at, archived, pinned, folder_id };
	};
	return id === null ? write() : orderedChatWrite(id, write);
}

export function applyChatReceipt(items: Summary[] | null, saved: Receipt, page: number, before?: Summary) {
	// Initial list reads observe the revision. A legacy id-only receipt has no sidebar data.
	if (!items || !hasSummary(saved)) return items;
	const existing = items.find(item => item.id === saved.id);
	if ((before && !existing) || (existing && existing.updated_at > saved.updated_at)) return items;
	if (saved.archived || saved.pinned || saved.folder_id != null) {
		return existing ? items.filter(item => item.id !== saved.id) : items;
	}
	const { id, created_at, updated_at } = saved;
	// A rename delivered while this save was pending owns the newer visible title.
	const title = existing && existing.title !== before?.title ? existing.title : saved.title;
	const time_range = getTimeRange(updated_at);
	if (existing?.title === title && existing.updated_at === updated_at && existing.created_at === created_at &&
		'time_range' in existing && existing.time_range === time_range) return items;
	const row = { ...existing, id, title, created_at, updated_at, time_range };
	const rows = [...items.filter(item => item.id !== id), row];
	const order = getSidebarChatSort();
	const sorted = order === 'name' ? sortSidebarChats(rows, order) : rows.sort(
		(a, b) => b.updated_at - a.updated_at || (a.id < b.id ? -1 : 1)
	);
	return sorted.slice(0, page * 60);
}
