import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', { single: true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch();
try {
	const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
	const posts = [];
	page.on('request', req => { if (req.method() === 'POST') posts.push(new URL(req.url()).pathname); });
	await installMobileOfflineApi(page);
	await page.route('**/api/config', route => route.fulfill({json: {
		name: 'Neve AI', version: '3.6.31', default_models: 'local/mobile-fixture',
		features: { auth: false, enable_websocket: true }
	}}));
	await page.routeWebSocket('**/ws/socket.io/**', ws => {
		ws.send('0' + JSON.stringify({sid:'engine', upgrades:[], pingInterval:60000, pingTimeout:20000, maxPayload:1000000}));
		ws.onMessage(data => { if (String(data).startsWith('40')) ws.send('40{"sid":"fixture"}'); });
	});
	let history;
	await page.route('**/api/v1/chats/new', route => {
		history = route.request().postDataJSON().chat;
		return route.fulfill({ json: { id: 'test-maximum', chat: history } });
	});
	await page.route('**/api/v1/chats/test-maximum', route => route.fulfill({ json: { id: 'test-maximum', chat: history } }));
	await page.route('**/api/chat/completions', route => route.fulfill({ json: { task_id: 'fixture' } }));
	const home = 'http://127.0.0.1:' + server.address().port + '/?model=local%2Fmobile-fixture';
	for (const maximum of [true, false]) {
		await page.goto(home);
		await page.locator('#thinking-dropdown-container > button').click();
		const level = page.locator('#reasoning-dropdown input[type=range]');
		await level.press('End');
		if (!maximum) await level.press('ArrowLeft');
		assert.equal(await level.inputValue(), maximum ? '4' : '3');
		await level.press('Escape');
		const sent = page.waitForRequest(req => new URL(req.url()).pathname === '/api/chat/completions', {timeout: 10000});
		await page.locator('#chat-input').fill('Teste');
		await page.locator('#chat-input').press('Enter');
		const { params } = (await sent.catch(async error => {
			throw new Error(`${error.message}; maximum=${maximum}; POST ${posts.join(', ')}; page: ${await page.locator('body').innerText()}`);
		})).postDataJSON();
		assert.equal(params.reasoning_mode, 'reasoning');
		assert.equal(params.reasoning_maximum, maximum);
		assert.equal(params.reasoning_unlimited, !maximum);
	}
	console.log('PASS: Maximum and Extra high send distinct native reasoning requests from the composer.');
} finally {
	await browser.close();
	server.close();
}
