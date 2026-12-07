// Fetch has no upload progress events. Keep the same response and abort contract for callers.
export function postWithProgress(url: string, body: Blob | FormData, headers: Headers,
	progress: (percent: number) => void, signal?: AbortSignal | null): Promise<Response> {
	return new Promise((resolve, reject) => {
		const xhr = new XMLHttpRequest();
		const abort = () => xhr.abort();
		if (signal?.aborted) { reject(new DOMException('Aborted', 'AbortError')); return; }
		xhr.open('POST', url);
		headers.forEach((value, name) => xhr.setRequestHeader(name, value));
		xhr.upload.onprogress = event => {
			if (event.lengthComputable && event.total > 0) progress(Math.floor(100 * event.loaded / event.total));
		};
		xhr.upload.onload = () => progress(100);
		xhr.onload = () => resolve(new Response(xhr.status === 204 ? null : xhr.responseText, { status: xhr.status }));
		xhr.onerror = () => reject(new TypeError('Failed to fetch'));
		xhr.onabort = () => reject(new DOMException('Aborted', 'AbortError'));
		xhr.onloadend = () => signal?.removeEventListener('abort', abort);
		signal?.addEventListener('abort', abort, { once: true });
		xhr.send(body);
	});
}
