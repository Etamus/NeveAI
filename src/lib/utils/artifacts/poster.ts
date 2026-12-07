import { openDB } from 'idb';
import type { ArtifactResult } from '../artifactResults';
import { rememberPoster } from '../libraryPosterImages';

const database = () => openDB('neve-rendered-artifact-posters', 1, {
	upgrade(db) { db.createObjectStore('images').createIndex('created', 'created'); }
});
export async function renderedPosterKey(item: ArtifactResult) {
	const value = JSON.stringify([3, item.type, item.id, item.content, item.files]);
	if (!globalThis.crypto?.subtle) return (await import('js-sha256')).sha256(value);
	const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value));
	return Array.from(new Uint8Array(digest), x => x.toString(16).padStart(2, '0')).join('');
}

export async function getRenderedPoster(item: ArtifactResult | string): Promise<Blob | undefined> {
	try {
		const id = typeof item === 'string' ? item : await renderedPosterKey(item);
		const db = await database();
		try { return (await db.get('images', id))?.blob; } finally { db.close(); }
	} catch { return undefined; }
}
export async function storeRenderedPoster(item: ArtifactResult, blob: Blob) {
	if (blob.size > 800_000) return;
	try {
		const id = await renderedPosterKey(item);
		await rememberPoster(id, blob, 'capture');
		const db = await database();
		try {
			const tx = db.transaction('images','readwrite');
			await tx.store.put({blob,created:Date.now()},id);
			if (await tx.store.count() > 64) await (await tx.store.index('created').openCursor())?.delete();
			await tx.done;
		} finally { db.close(); }
	} catch { /* Thumbnails are optional when browser storage is unavailable. */ }
}
