import { read, utils } from 'xlsx';
import type { BinarySheet } from './binarySpreadsheet';

self.onmessage = ({ data }: MessageEvent<ArrayBuffer>) => {
	try {
		const book = read(data, { type: 'array' });
		const sheets: BinarySheet[] = book.SheetNames.map(name => {
			const rows = new Map<number, string[]>();
			const columns = new Set<number>();
			for (const [address, cell] of Object.entries(book.Sheets[name])) {
				if (address.startsWith('!') || ((cell.v == null || cell.v === '') && !cell.f)) continue;
				const { r, c } = utils.decode_cell(address);
				if (!rows.has(r)) rows.set(r, []);
				rows.get(r)![c] = cell.v == null || cell.v === '' ? '=' + cell.f : (cell.w ?? String(cell.v));
				columns.add(c);
			}
			return {
				name,
				columns: Array.from(columns).sort((a,b) => a-b).map(c => ({ c, label: utils.encode_col(c) })),
				rows: Array.from(rows).sort(([a],[b]) => a-b)
			};
		});
		self.postMessage({ sheets });
	} catch (error) {
		self.postMessage({ error: String(error) });
	}
};
