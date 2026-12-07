import type { ArtifactResult } from './artifactResults';
import { NEVEAI_API_BASE_URL } from '$lib/constants';

export type ArtifactEditTarget = { name: string; source: string; language?: string; message_id: string; stack_symbols?: string[] } &
	({ mode?: undefined; instruction?: undefined } | { mode: 'edit'; instruction: string });
export const explicitEditFilename = (name: string) => /\.(?:html?|css|js|jsx|ts|tsx|mjs|cjs|svg|json)$/i.test(name);
export const editInstructionTooLong = (text: string) => new Blob([text]).size > 16 * 1024;
export type ArtifactCardRef = { messageId: string; artifactId: string } | { messageId: string; fileId: string };
export const stageArtifactCard = (detail: ArtifactCardRef) =>
	window.dispatchEvent(new CustomEvent('neve:stage-artifact-edit', { detail }));
export type ArtifactEditRequest = { prompt: string; target: ArtifactEditTarget; previewId?: string };

export function requestArtifactEdit(prompt: string, target: ArtifactEditTarget, previewId?: string) {
	if (!prompt.trim() || !target.message_id) return;
	window.dispatchEvent(new CustomEvent<ArtifactEditRequest>('neve:artifact-edit', { detail: { prompt, target, previewId } }));
}

export function previewEditTarget(item: ArtifactResult, message_id: string): ArtifactEditTarget {
	const file = item.files?.find(f => f.path === (item.generatedFile?.path ?? item.entry));
	const inlineParts = file?.language === 'html' && item.files?.every(f => ['index.html','styles.css','main.js'].includes(f.path)) &&
		!/(?:src|href)\s*=\s*["'](?:\.\/)?(?:styles\.css|main\.js)["']|type\s*=\s*["']module["']/i.test(file.content);
	if (file && (item.generatedFile?.path || !inlineParts || item.files?.length === 1)) {
		const name = item.generatedFile || (file.path === 'index.html' && item.files?.length === 1) ? item.filename : file.path.split('/').at(-1)!;
		return {message_id, name, source:file.content, language:file.language};
	}
	return {message_id, name:item.filename, source:item.content, language:item.type === 'svg' ? 'svg' : 'html'};
}

export const maxEditFileBytes = 4 * 1024 * 1024;
const binaryExtension = /\.(?:zip|gz|bz2|7z|rar|xz|pdf|png|jpe?g|gif|webp|bmp|ico|tiff?|mp[34]|wav|ogg|webm|mov|avi|woff2?|ttf|exe|dll|wasm|docx?|pptx?|xlsx?|parquet|sqlite3?|db)$/i;
const binaryMime = /^(?:(?:image|audio|video|font)\/|application\/(?:pdf|zip|gzip|x-(?:zip|gzip|7z|rar|tar)|wasm|msword|vnd\.(?:ms-|openxmlformats)|x-dosexec))/;

export function readableEditFile(name: string, mime = '', size?: number) {
	const type = mime.split(';', 1)[0].trim().toLowerCase();
	return !!name && !binaryExtension.test(name) && (type === 'image/svg+xml' || !binaryMime.test(type)) &&
		!(typeof size === 'number' && size > maxEditFileBytes);
}

export async function fetchEditFile(id: string, name: string, signal: AbortSignal) {
	const response = await fetch(`${NEVEAI_API_BASE_URL}/files/${encodeURIComponent(id)}/content`, {
		credentials: 'include', redirect: 'error', signal,
		headers: localStorage.token ? { authorization: `Bearer ${localStorage.token}` } : {}
	});
	return readEditFile(response, name);
}

// Refuse partial sources. Content-Length can be absent or inaccurate (e.g. gzip).
export async function readEditFile(response: Response, name: string): Promise<string> {
	const length = Number(response.headers.get('content-length'));
	if (!response.ok || response.status === 206 || !response.body ||
		!readableEditFile(name, response.headers.get('content-type') ?? '', length)) {
		await response.body?.cancel();
		throw new Error('Unreadable edit source');
	}
	const reader = response.body.getReader();
	const chunks: Uint8Array[] = [];
	let used = 0;
	try {
		for (;;) {
			const { done, value } = await reader.read();
			if (done) break;
			if (used + value.length > maxEditFileBytes || value.some(b => (b < 32 && b !== 9 && b !== 10 && b !== 13) || b === 127))
				throw new Error('Unreadable edit source');
			chunks.push(value);
			used += value.length;
		}
		const bytes = new Uint8Array(used);
		let offset = 0;
		for (const part of chunks) { bytes.set(part, offset); offset += part.length; }
		const signature = String.fromCharCode(...bytes.subarray(0, 8));
		if (/^(?:%PDF-|GIF8[79]a|%!PS-)/.test(signature)) throw new Error('Unreadable edit source');
		return new TextDecoder('utf-8', { fatal: true, ignoreBOM:true }).decode(bytes);
	} catch (error) {
		await reader.cancel();
		throw error;
	} finally {
		reader.releaseLock();
	}
}
