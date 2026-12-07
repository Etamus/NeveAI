import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { installMobileOfflineApi } from '../../../../scripts/fixtures/mobile-offline-api.mjs';

vi.mock('$lib/constants', () => ({ NEVEAI_API_BASE_URL: '/api/v1' }));
vi.mock('$lib/utils', () => ({ getTimeRange: () => 'Today' }));

let api: typeof import('./snapshot');
let chats: typeof import('./index');
beforeEach(async () => {
	vi.resetModules(); // A new tab, including its capability cache and write queue.
	api = await import('./snapshot');
	chats = await import('./index');
});
afterEach(() => { vi.unstubAllGlobals(); });

const node = (id: string, parentId: string | null) => ({ id, parentId, content: id });
const tree = () => ({ history: { currentId: 'a', messages: { root: node('root', null), a: node('a', 'root'), b: node('b', 'root') } } });
const receipt = (id: string, time = 1) => ({
	id, title: id, updated_at: time, created_at: 1, archived: false, pinned: false, folder_id: null
});
const json = (value: any, status = 200) => Response.json(value, { status });
function gate() {
	let resolve!: (result: Response) => void;
	const promise = new Promise<Response>(r => { resolve = r; });
	return { resolve, promise };
}

it('freezes snapshots before enqueue, orders same-chat writes and reads, and lets another chat finish first', async () => {
	const first = gate();
	const requests: { url: string; body?: any }[] = [];
	vi.stubGlobal('fetch', async (url: string, options: RequestInit) => {
		requests.push({ url, body: options.body && JSON.parse(String(options.body)) });
		return requests.length === 1 ? first.promise : json(receipt(url.includes('/B/') ? 'B' : 'A'));
	});
	const chat = tree();
	const old = api.saveChatSnapshot('t', 'A', chat);
	chat.history.currentId = 'b';
	const edit = api.saveChatSnapshot('t', 'A', chat);
	chat.history.messages.b.content = 'not part of either snapshot';
	const rename = chats.updateChatById('t', 'A', { title: 'rename' });
	const reload = chats.getChatById('t', 'A');
	await api.saveChatSnapshot('t', 'B', chat);
	expect(requests.map(r => r.url)).toEqual(['/api/v1/chats/A/snapshot', '/api/v1/chats/B/snapshot']);
	first.resolve(json(receipt('A')));
	await Promise.all([old, edit, rename, reload]);
	expect(requests.map(r => r.url.split('/chats/')[1])).toEqual(['A/snapshot', 'B/snapshot', 'A/snapshot', 'A', 'A']);
	expect(requests[0].body.chat.history.currentId).toBe('a');
	expect(requests[2].body.chat.history.currentId).toBe('b');
	expect(requests[2].body.chat.history.messages.b.content).toBe('b');
	expect(requests[3].body).toEqual({ chat: { title: 'rename' } });
	expect(api.pendingChatWrite('A')).toBeUndefined();
});

it.each([[404, 'Not Found'], [405, 'Method Not Allowed']] as const)(
	'probes a legacy server once (%i), preserving the exact projection in every fallback', async (status, detail) => {
		const post = vi.fn(async (url, _options) => url.endsWith('/snapshot') ? json({ detail }, status) : json(receipt('A')));
		vi.stubGlobal('fetch', post);
		const chat = tree(), { root, b } = chat.history.messages;
		await api.saveChatSnapshot('t', null, chat, 'folder');
		await api.saveChatSnapshot('t', 'A', chat, undefined, [root, b]);
		const override = [{ ...b, content: 'before outlet ran' }];
		await api.saveChatSnapshot('t', 'A', chat, undefined, override);
		expect(post.mock.calls.map(([url]) => url.split('/chats/')[1])).toEqual(['new/snapshot', 'new', 'A', 'A']);
		const bodies = post.mock.calls.map(([, opts]) => JSON.parse(opts.body));
		expect(bodies[0].chat).not.toHaveProperty('messages');
		expect(bodies[1]).toEqual({ folder_id: 'folder', chat: { ...chat, messages: [root, chat.history.messages.a] } });
		expect(bodies[2].chat.messages).toEqual([root, b]);
		expect(bodies[3].chat.messages).toEqual(override);
		expect(chat).not.toHaveProperty('messages');
	}
);

it('uses references for a noncurrent projection, but preserves literal outlet data that differs from history', async () => {
	const post = vi.fn(async (_url, _opts) => json(receipt('A')));
	vi.stubGlobal('fetch', post);
	const chat = tree(), { root, b } = chat.history.messages;
	await api.saveChatSnapshot('t', 'A', chat, undefined, [root, b]);
	const literal = { ...b, content: 'different' };
	await api.saveChatSnapshot('t', 'A', chat, undefined, [root, literal]);
	expect(JSON.parse(post.mock.calls[0][1].body)).toEqual({ chat, message_ids: ['root', 'b'] });
	expect(JSON.parse(post.mock.calls[1][1].body)).toEqual({ chat: { ...chat, messages: [root, literal] } });
});

it.each([
	['network failure', () => Promise.reject(new Error('connection lost'))],
	['commit error', () => json({ detail: 'disk full' }, 500)],
	['foreign owner', () => json({ detail: 'denied' }, 401)],
	['missing chat', () => json({ detail: 'chat not found' }, 404)],
	['empty success', () => json({})],
	['incomplete compact receipt', () => json({ id: 'A' })]
])('never retries %s or poisons the next queued write', async (_reason, fail: () => any) => {
	const post = vi.fn().mockImplementationOnce(fail).mockResolvedValueOnce(json(receipt('A')));
	vi.stubGlobal('fetch', post);
	const failed = api.saveChatSnapshot('t', 'A', tree());
	const next = api.saveChatSnapshot('t', 'A', tree());
	await expect(failed).rejects.toBeDefined();
	await expect(next).resolves.toEqual(receipt('A'));
	expect(post.mock.calls.map(([url]) => url)).toEqual(Array(2).fill('/api/v1/chats/A/snapshot'));
	expect(api.sidebarWriteRevision).toBe(1);
});

it('does not let an older list response erase a committed receipt', async () => {
	const stale = gate();
	const get = vi.fn().mockReturnValueOnce(stale.promise).mockResolvedValueOnce(json([receipt('A')]));
	vi.stubGlobal('fetch', (url: string) => url.endsWith('/snapshot') ? json(receipt('A')) : get(url));
	const list = chats.getChatList('t', 2);
	await api.saveChatSnapshot('t', 'A', tree());
	stale.resolve(json([receipt('stale')]));
	expect(await list).toEqual([{ ...receipt('A'), time_range: 'Today' }]);
	expect(get.mock.calls.map(([url]) => url)).toEqual(Array(2).fill('/api/v1/chats/?page=2'));
});

it('keeps the loaded page window, sort, visibility, and concurrent sidebar edits', () => {
	const rows = Array.from({ length: 120 }, (_, i) => receipt(String(i).padStart(3, '0'), 200 - i));
	const updated = api.applyChatReceipt(rows, receipt('119', 500), 2, rows[119])!;
	expect(updated).toHaveLength(120);
	expect(updated.map(r => r.id)).toEqual(['119', ...rows.slice(0, 119).map(r => r.id)]);
	for (const hidden of [{ archived: true }, { pinned: true }, { folder_id: 'folder' }]) {
		expect(api.applyChatReceipt(rows, { ...receipt('new'), ...hidden }, 2)).toBe(rows);
	}
	expect(api.applyChatReceipt(rows, receipt('deleted', 500), 2, receipt('deleted'))).toBe(rows);
	expect(api.applyChatReceipt(rows, receipt('119', 1), 2)).toBe(rows);
	const renamed = [{ ...receipt('119'), title: 'new title' }];
	expect(api.applyChatReceipt(renamed, receipt('119', 500), 1, rows[119])![0].title).toBe('new title');
	vi.stubGlobal('localStorage', { getItem: () => 'name' });
	expect(api.applyChatReceipt(rows, receipt('zzz', 999), 2)).toEqual(rows);
	expect(api.applyChatReceipt(rows, { ...receipt('zzz'), title: '001a' }, 2)!.map(r => r.id))
		.toEqual(['000', '001', 'zzz', ...rows.slice(2, 119).map(r => r.id)]);
});

it('the offline API models a missing snapshot route without changing unrelated writes', async () => {
	const routes = new Map();
	await installMobileOfflineApi({ route: (path, fn) => routes.set(path, fn) });
	const handle = (path: string) => routes.get('**/api/**')({
		request: () => ({ method: () => 'POST', url: () => 'http://offline/api/v1/' + path }),
		fulfill: (response: any) => response
	});
	expect(handle('chats/new/snapshot')).toEqual({ status: 404, json: { detail: 'Not Found' } });
	expect(handle('chats/some-id/snapshot').status).toBe(404);
	expect(handle('chats/new')).toEqual({ json: {} });
});

it('measures the serialized 1,000-message write sent by the transport', async () => {
	const id = (i: number) => `00000000-0000-4000-8000-${String(i).padStart(12, '0')}`;
	const messages = Array.from({ length: 1000 }, (_, i) => ({
		id: id(i), parentId: i ? id(i - 1) : null, childrenIds: i < 999 ? [id(i + 1)] : [],
		role: i % 2 ? 'assistant' : 'user', timestamp: 1700000000 + i,
		content: 'x'.repeat(2200), custom: { flag: true }
	}));
	const chat = { models: ['m'], history: { currentId: id(999), messages: Object.fromEntries(messages.map(m => [m.id, m])) }, files: [], params: {} };
	const post = vi.fn(async (_url, _opts) => json(receipt('A')));
	vi.stubGlobal('fetch', post);
	await api.saveChatSnapshot('t', 'A', chat);
	const before = Buffer.byteLength(JSON.stringify({ chat: { ...chat, messages } }));
	const after = Buffer.byteLength(post.mock.calls[0][1].body);
	expect(after / before).toBeLessThan(0.51);
	console.info(`1,000 messages: legacy request ${before} B; snapshot request ${after} B (uncompressed JSON)`);
});
