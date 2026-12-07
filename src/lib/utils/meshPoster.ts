import { openDB } from 'idb';
import { sha256 } from 'js-sha256';

const openCache = () => openDB('neve-mesh-posters-v1', 1, {
	upgrade(db) { db.createObjectStore('posters').createIndex('created', 'created'); }
});

async function cached(key: string): Promise<Blob | undefined> {
	const db = await openCache();
	try { return (await db.get('posters', key))?.blob; }
	finally { db.close(); }
}

async function persist(key: string, blob: Blob) {
	const db = await openCache();
	try {
		const tx = db.transaction('posters', 'readwrite');
		await Promise.all([tx.done, (async () => {
			await tx.store.put({blob, created: Date.now()}, key);
			if (await tx.store.count() > 128) {
				const oldest = await tx.store.index('created').openCursor();
				await oldest?.delete();
			}
		})()]);
	} finally { db.close(); }
}

// A worker is disposable: do not keep a decoded GLB or a WebGL context between jobs.
async function render(source: Blob, signal: AbortSignal): Promise<Blob> {
	if (typeof Worker !== 'undefined' && typeof OffscreenCanvas !== 'undefined') {
		let worker: Worker | undefined;
		try { worker = new Worker(new URL('./meshPoster.worker.ts', import.meta.url), {type: 'module'}); }
		catch { /* A CSP may disallow workers. */ }
		if (worker) {
			let stop: (() => void) | undefined;
			try {
				const blob = await new Promise<Blob | undefined>((resolve, reject) => {
					stop = () => reject(signal.reason);
					signal.addEventListener('abort', stop, {once: true});
					worker.onmessage = ({data}) => data.error ? reject(new Error(data.error)) : resolve(data.blob);
					worker.onerror = event => { event.preventDefault(); resolve(undefined); };
					worker.onmessageerror = () => reject(new Error('Unable to read mesh poster'));
					worker.postMessage(source);
				});
				if (blob) return blob;
			} finally {
				if (stop) signal.removeEventListener('abort', stop);
				worker.terminate();
			}
		}
	}
	signal.throwIfAborted();
	const { meshPosterFrame } = await import('./meshPosterFrame');
	signal.throwIfAborted();
	return meshPosterFrame(source, document.createElement('canvas'), signal);
}

type Result = {blob: Blob} | {error: unknown};
type Job = {
	url: URL; token: string; controller: AbortController;
	listeners: Set<(result: Result) => void>;
};
const jobs = new Map<string, Job>();
let running = false;

async function generate(key: string, {url, token, controller: {signal}}: Job) {
	const hit = await cached(key).catch(() => undefined);
	signal.throwIfAborted();
	if (hit) return hit;
	const response = await fetch(url, {signal, headers: token ? {Authorization: 'Bearer ' + token} : {}});
	if (!response.ok) throw new Error('GLB unavailable: HTTP ' + response.status);
	const source = await response.blob();
	signal.throwIfAborted();
	const blob = await render(source, signal);
	signal.throwIfAborted();
	// A disabled or full database must not hide a successfully rendered poster.
	await persist(key, blob).catch(() => {});
	return blob;
}

async function drain() {
	if (running) return;
	running = true;
	try {
		while (jobs.size) {
			const [key, job] = jobs.entries().next().value!;
			try {
				const blob = await generate(key, job);
				for (const finish of job.listeners) finish({blob});
			} catch (error) {
				for (const finish of job.listeners) finish({error});
			} finally {
				// An aborted job may already have been replaced with a fresh request.
				if (jobs.get(key) === job) jobs.delete(key);
			}
		}
	} finally { running = false; }
}

/** One static frame per versioned source URL. The caller owns any URL.createObjectURL(blob). */
export async function getMeshPoster(sourceUrl: string, signal?: AbortSignal): Promise<Blob> {
	signal?.throwIfAborted();
	const url = new URL(sourceUrl, document.baseURI);
	url.hash = '';
	const token = url.origin === location.origin && url.pathname.startsWith('/api/')
		? localStorage.getItem('token') || '' : '';
	// Do not store bearer tokens or signed URLs in IndexedDB keys.
	const key = sha256(JSON.stringify([token, url.href]));
	const job: Job = jobs.get(key) ?? {url, token, controller: new AbortController(), listeners: new Set()};
	jobs.set(key, job);
	return new Promise<Blob>((resolve, reject) => {
		const finish = (result: Result) => {
			signal?.removeEventListener('abort', abort);
			job.listeners.delete(finish);
			if ('blob' in result) resolve(result.blob);
			else reject(result.error);
		};
		const abort = () => {
			finish({error: signal?.reason});
			if (!job.listeners.size) {
				jobs.delete(key);
				job.controller.abort();
			}
		};
		signal?.addEventListener('abort', abort, {once: true});
		job.listeners.add(finish);
		void drain();
	});
}
