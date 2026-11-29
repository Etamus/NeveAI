export type BinarySheet = {
	name: string;
	columns: { c: number; label: string }[];
	rows: [number, string[]][];
};

export const isBinarySpreadsheet = (name = '', mime = '') =>
	/\.xls[bm]$/i.test(name) || /^application\/vnd\.ms-excel\.sheet\.(?:binary\.)?macroenabled\.12$/i.test(mime);

export function readBinarySpreadsheet(buffer: ArrayBuffer, signal?: AbortSignal): Promise<BinarySheet[]> {
	return new Promise((resolve, reject) => {
		signal?.throwIfAborted();
		const worker = new Worker(new URL('./binarySpreadsheet.worker.ts', import.meta.url), { type: 'module' });
		const close = () => {
			signal?.removeEventListener('abort', abort);
			worker.terminate();
		};
		const abort = () => { close(); reject(new DOMException('Aborted', 'AbortError')); };
		signal?.addEventListener('abort', abort, { once: true });
		worker.onmessage = ({ data }) => {
			close();
			if (data.error) reject(new Error(data.error));
			else resolve(data.sheets);
		};
		worker.onerror = event => { close(); reject(new Error(event.message)); };
		worker.postMessage(buffer, [buffer]);
	});
}
