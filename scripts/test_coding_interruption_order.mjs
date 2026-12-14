import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { preview } from 'vite';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = await preview({ configFile: false, build: { outDir: 'build' },
	preview: { host: '127.0.0.1', port: 0 } });
let browser;
try {
	browser = await chromium.launch(process.env.TEST_BROWSER ? { executablePath: process.env.TEST_BROWSER } : { channel: 'msedge' });
	const page = await browser.newPage({ locale: 'pt-BR' });
	await installMobileOfflineApi(page);
	const id = 'interrupted-order';
	const model = 'local/mobile-fixture';
	let parentId = null;
	const messages = {};
	for (const [name, review] of [['edit', false], ['review', true], ['normal']]) {
		const u = `user-${name}`, a = `reply-${name}`;
		messages[u] = { id: u, role: 'user', content: name, parentId, childrenIds: [a] };
		if (parentId) messages[parentId].childrenIds.push(u);
		messages[a] = {
			id: a, parentId: u, childrenIds: [], role: 'assistant', model, done: true, generationInterrupted: true,
			content: review ? 'Generated response before the review' : '',
			...(review === false ? { artifact_edit: true } : {}),
			statusHistory: name === 'normal' ? [] : [
				{ action: 'artifact_edit', step: 1, placement: review ? 'after_content' : 'before_content',
					description: 'Current inspection: ' + name, done: true },
				{ action: 'artifact_edit', step: 2, placement: review ? 'after_content' : 'before_content',
					description: 'Current validation: ' + name, done: false }
			]
		};
		parentId = a;
	}
	await page.route(`**/api/v1/chats/${id}`, route => route.fulfill({
		json: { id, chat: { history: { messages, currentId: parentId }, models: [model] } }
	}));
	await page.goto(`http://127.0.0.1:${server.httpServer.address().port}/c/${id}`);
	const stops = page.locator('[data-coding-interrupted]');
	await stops.nth(1).waitFor();
	for (const [index, label] of ['edit', 'review'].entries()) {
		const stage = page.getByText('Current validation: ' + label, { exact: true });
		const stop = stops.nth(index);
		assert.equal(await stop.innerText(), 'Edição interrompida.');
		assert((await stage.boundingBox()).y < (await stop.boundingBox()).y, 'The interruption must follow the last coding step');
	}
	assert.equal(await page.locator('[data-interrupted-placeholder]').innerText(), 'Resposta interrompida.');
	console.log('PASS: interrupted direct edit, post-response review, and ordinary response');
} finally {
	await browser?.close();
	await new Promise(resolve => server.httpServer.close(resolve));
}
