type PosterOrigin = 'fallback' | 'stored' | 'capture';
const warm = new Map<string, { url: string; captured: boolean }>();
const changes = new EventTarget();
let warmSize = 0;

export function warmPoster(id: string) {
	const hit = warm.get(id);
	if (hit) { warm.delete(id); warm.set(id, hit); }
	return hit;
}

export function watchPoster(id: string, show: (url: string) => void) {
	const update = () => { const hit = warmPoster(id); if (hit) show(hit.url); };
	changes.addEventListener(id, update);
	update();
	return () => changes.removeEventListener(id, update);
}

export async function rememberPoster(id: string, blob: Blob, origin: PosterOrigin, signal?: AbortSignal) {
	const url = await new Promise<string>((resolve, reject) => {
		const reader = new FileReader();
		reader.onload = () => resolve(String(reader.result));
		reader.onerror = () => reject(reader.error);
		reader.readAsDataURL(blob);
	});
	signal?.throwIfAborted();
	const old = warm.get(id);
	// A late fallback or storage read cannot supersede a newly published capture.
	if (old && origin !== 'capture' && (old.captured || origin === 'fallback')) return;
	warmSize += url.length - (old?.url.length ?? 0);
	warm.delete(id);
	warm.set(id, { url, captured: origin !== 'fallback' });
	while (warmSize > 5_000_000 || warm.size > 64) {
		const oldest = warm.keys().next().value!;
		warmSize -= warm.get(oldest)!.url.length;
		warm.delete(oldest);
	}
	changes.dispatchEvent(new Event(id));
}
