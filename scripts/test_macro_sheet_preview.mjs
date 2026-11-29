import assert from 'node:assert/strict';
import { readdirSync } from 'node:fs';
import { createServer } from 'node:http';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import sirv from 'sirv';
import * as XLSX from 'xlsx';

const root = process.env.NEVE_BUILD_DIR || 'backend/neveai/frontend';
const folder = '/_app/immutable/workers/';
const worker = readdirSync(root + folder).find(f => /^binarySpreadsheet\.worker-.*\.js$/.test(f));
assert.ok(worker, 'Build the frontend first');
const server = createServer(sirv(root));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch({ executablePath: process.env.NEVE_TEST_BROWSER });
try {
	const page = await browser.newPage();
	await page.goto('http://127.0.0.1:' + server.address().port + '/robots.txt');
	for (const bookType of ['xlsm', 'xlsb']) {
		const book = XLSX.utils.book_new();
		XLSX.utils.book_append_sheet(book, XLSX.utils.aoa_to_sheet([['Produto','Quantidade'],['Café',37]]), 'Estoque');
		const bytes = Array.from(XLSX.write(book, { bookType, type: 'buffer' }));
		const result = await page.evaluate(({ url, bytes }) => new Promise((resolve, reject) => {
			const w = new Worker(url, { type: 'module' });
			const timer = setTimeout(() => { w.terminate(); reject(Error('timeout')); }, 10000);
			w.onmessage = ({ data }) => { clearTimeout(timer); w.terminate(); resolve(data); };
			w.onerror = e => { clearTimeout(timer); w.terminate(); reject(Error(e.message)); };
			w.postMessage(Uint8Array.from(bytes).buffer);
		}), { url: folder + worker, bytes });
		assert.equal(result.sheets?.[0].name, 'Estoque', result.error);
		assert.deepEqual(result.sheets[0].rows[1], [1, ['Café', '37']]);
		console.log('PASS: published preview worker, ' + bookType);
	}
} finally {
	await browser.close();
	server.close();
}
