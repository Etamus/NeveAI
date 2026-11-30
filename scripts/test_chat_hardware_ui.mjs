import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', {single:true}));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch({executablePath:process.env.TEST_BROWSER});
try {
	const page = await browser.newPage({viewport:{width:1440,height:900}});
	page.setDefaultTimeout(10000);
	await installMobileOfflineApi(page);
	await page.routeWebSocket('**/ws/socket.io/**', ws => {
		ws.send('0' + JSON.stringify({sid:'engine',upgrades:[],pingInterval:60000,pingTimeout:20000,maxPayload:1000000}));
		ws.onMessage(data => { if (String(data).startsWith('40')) ws.send('40{"sid":"fixture"}'); });
	});
	await page.route('**/api/config', r => r.fulfill({json:{name:'Neve AI',version:'3.5.45',
		default_models:'local/mobile-fixture',features:{auth:false,enable_websocket:true}}}));
	let loads = 0, acknowledge;
	const gate = new Promise(resolve => { acknowledge = resolve; });
	await page.route('**/llamacpp/models/load', r => { loads++; return r.abort(); });
	await page.route('**/api/v1/chats/new', r => r.fulfill({json:{id:'queue-fixture',chat:r.request().postDataJSON().chat}}));
	await page.route('**/api/chat/completions', async r => {
		await gate;
		await r.fulfill({json:{task_id:'queued-fixture'}});
	});
	await page.addInitScript(() => localStorage.setItem('llamacpp_load_context', '4096'));
	await page.goto('http://127.0.0.1:' + server.address().port + '/?model=local/mobile-fixture');
	await page.locator('#chat-input').pressSequentially('Hello');
	const submission = page.waitForRequest(r => r.url().endsWith('/api/chat/completions'));
	await page.locator('#chat-input').press('Enter');
	const body = (await submission).postDataJSON();
	assert.equal(body.model, 'local/mobile-fixture');
	assert.equal(body.local_load_profile.n_ctx, 4096);
	assert.equal(loads, 0);
	await page.locator('#send-message-button[type="button"]').click();
	const cancelled = page.waitForRequest(r => r.url().endsWith('/stop/queued-fixture'));
	acknowledge();
	await cancelled;
	console.log('PASS: local model profile sent with chat, no separate model load, Stop works before task acknowledgment');
} finally { await browser.close(); server.close(); }
