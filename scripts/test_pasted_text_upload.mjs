import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const { chromium } = await import('playwright').catch(error => {
	if (error.code !== 'ERR_MODULE_NOT_FOUND') throw error;
	return import('../logs/ui-image-26/node_modules/playwright/index.mjs');
});
const server = createServer(sirv('backend/neveai/frontend', { single: true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const base = 'http://127.0.0.1:' + server.address().port;
let browser;
try {
	browser = await chromium.launch({ executablePath: process.env.TEST_BROWSER, chromiumSandbox: true });
	const page = await browser.newPage({ serviceWorkers: 'block' });
	page.setDefaultTimeout(8000);
	await page.route('**/*', route => new URL(route.request().url()).origin === base
		&& route.request().method() === 'GET' ? route.continue() : route.abort());
	await page.routeWebSocket('**/*', socket => socket.close());
	await installMobileOfflineApi(page);
	const id = '00000000-0000-4000-b000-000000000001';
	const value = '  <script>const dado = "ação";</script>\n'.repeat(650) + '  ';
	await page.route('**/api/v1/files/?*', route => route.fulfill({json: {
		id, filename: 'Texto colado.txt', data: {status: 'completed'}, meta: {clipboard_index: 'deferred'}
	}}));
	await page.route('**/api/v1/files/*/process/status*', route => route.fulfill({
		contentType: 'text/event-stream', body: 'data: {"status":"completed"}\n\ndata: [DONE]\n\n'
	}));
	await page.goto(base);
	const input = page.locator('#chat-input');
	await input.click();
	const posted = page.waitForRequest(r => r.method() === 'POST' && new URL(r.url()).pathname === '/api/v1/files/');
	const cancelled = await input.evaluate((node, text) => {
		const transfer = new DataTransfer();
		transfer.setData('text/plain', text);
		return !node.dispatchEvent(new ClipboardEvent('paste', {clipboardData:transfer, bubbles:true, cancelable:true}));
	}, value);
	assert.ok(cancelled, 'Large paste should become a file, not a second copy in the composer');
	const request = await posted;
	const data = await new Response(request.postDataBuffer(), { headers: {
		'Content-Type': request.headers()['content-type']
	}}).formData();
	assert.deepEqual(JSON.parse(data.get('metadata')), {pastedText: true});
	assert.equal(await data.get('file').text(), value);
	assert.equal(data.get('file').name, 'Texto colado.txt');
	console.log('PASS real composer paste: deferred hint and exact accented HTML/whitespace');
} finally {
	await browser?.close();
	await new Promise(resolve => server.close(resolve));
}
