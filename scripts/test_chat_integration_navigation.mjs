import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', { single: true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch({ executablePath: process.env.TEST_BROWSER });
try {
	const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
	page.setDefaultTimeout(10000);
	const errors = [];
	page.on('pageerror', e => errors.push(e.message));
	await installMobileOfflineApi(page);
	const model = 'local/mobile-fixture';
	const chats = ['web-test', 'files-test'].map(id => ({ id, title: id, updated_at: 1700000000 }));
	await page.route('**/api/v1/chats/?**', r => r.fulfill({ json: chats }));
	for (const item of chats) {
		const isWeb = item.id === 'web-test';
		const history = { currentId: 'reply', messages: {
			ask: { id: 'ask', role: 'user', content: 'Question', parentId: null, childrenIds: ['reply'],
				...(isWeb ? {} : { composerIntegration: { native: 'file_generation', tools: [] } }) },
			reply: { id: 'reply', role: 'assistant', content: item.title+'\n\n```html\n<!doctype html><html><body>'+item.title+'</body></html>\n```', model, done: true, parentId: 'ask',
				childrenIds: [], statusHistory: isWeb ? [{ action: 'web_search', done: true }] : [] }
		} };
		await page.route('**/api/v1/chats/' + item.id, r => r.fulfill({ json: { ...item, chat: { history, models: [model] } } }));
	}
	const home = 'http://127.0.0.1:' + server.address().port;
	const visit = id => page.locator('a[href="/c/' + id + '"]:visible').first().click();
	const chip = page.locator('#message-input-container .chip-label:visible');
	await page.goto(home + '/c/web-test');
	await chip.waitFor();
	const webLabel = await chip.textContent();
	assert.match(webLabel, /Busca|Search/i);
	const panel=page.locator('#artifacts-container:visible');
	await page.locator('[data-artifact-open]').first().click();
	await panel.waitFor();
	await visit('files-test');
	await page.locator('[data-file-generation-chip]:visible').waitFor();
	assert.equal(await panel.count(),0,'A different chat must not inherit the open artifact');
	await visit('web-test');
	await panel.waitFor();
	await panel.locator('[data-window-close]').click();
	await chip.filter({ hasText: webLabel }).waitFor();
	await chip.click(); // Direct removal, with no draft or subsequent send.
	await visit('files-test');
	await page.locator('[data-file-generation-chip]:visible').waitFor();
	await visit('web-test');
	await page.locator('#message-input-container:visible').waitFor();
	await page.waitForFunction(() => document.querySelector('#message-reply')?.textContent.includes('web-test'));
	assert.equal(await chip.count(), 0);
	await page.reload();
	await page.locator('#message-input-container:visible').waitFor();
	await page.waitForFunction(() => document.querySelector('#message-reply')?.textContent.includes('web-test'));
	assert.equal(await chip.count(), 0);
	let created;
	await page.route('**/api/v1/chats/new', r => {
		created = r.request().postDataJSON().chat;
		return r.fulfill({ json: { id: 'new-web-test', chat: created } });
	});
	await page.route('**/api/chat/completions', r => r.fulfill({ json: { task_id: 'fixture-task' } }));
	await page.route('**/api/v1/chats/new-web-test', r => r.fulfill({ json: { id: 'new-web-test', chat: created } }));
	const testModel = 'test-engine';
	await page.route(/\/api\/models(?:\/base)?\/?(?:\?.*)?$/, r => r.fulfill({ json: { data: [{ id: testModel, name: testModel, owned_by: 'test', info: { meta: {} } }] } }));
	if (process.env.DEBUG_NAV) page.on('console', msg => console.log(msg.type(), msg.text()));
	await page.goto(home + '/?model=' + testModel);
	await page.locator('[data-suggest-integration="web_search"]').click();
	await page.locator('#chat-input').pressSequentially('Search the web');
	await page.locator('#chat-input').press('Enter');
	await page.waitForURL('**/c/new-web-test').catch(async e => {
		throw new Error(e.message + '\n' + await page.locator('body').innerText() + '\n' + errors.join('\n'));
	});
	const request = Object.values(created.history.messages).find(m => m.role === 'user');
	assert.deepEqual(request.composerIntegration, { native: 'web_search', tools: [] });
	await page.evaluate(() => {
		localStorage.removeItem('neveai.chat-integration:mobile-fixture-user:new-web-test');
		sessionStorage.clear();
	});
	await page.goto(home + '/c/new-web-test');
	await chip.filter({ hasText: webLabel }).waitFor();
	let pendingPrepare;
	created = null;
	await page.route(/\/api\/models(?:\/base)?\/?(?:\?.*)?$/, r => r.fulfill({ json: {
		data:[{id:model, name:model, owned_by:'llamacpp',info:{meta:{}}}]
	} }));
	await page.route('**/api/chat/prepare-local', r => { pendingPrepare = r; });
	await page.goto(home+'/?model='+encodeURIComponent(model));
	await page.locator('#chat-input').fill('First local message');
	await page.locator('#chat-input').press('Enter');
	for (let n=0; n<100 && !pendingPrepare; n++) await page.waitForTimeout(50);
	assert.ok(pendingPrepare, 'The new chat must prepare its local model');
	assert.equal(created, null);
	assert.equal(new URL(page.url()).pathname, '/');
	assert.equal(await page.locator('#chat-input').innerText(), 'First local message');
	assert.ok(await page.locator('#send-message-button').isDisabled());
	assert.ok(await page.locator('#send-message-button svg.composer-submit-glyph path').isVisible(), 'Keep the send arrow visible while the local model loads');
	await pendingPrepare.fulfill({status:409,json:{detail:'Wait for the current generation to finish before loading another model.'}});
	await page.getByText(/Aguarde a geração atual terminar|Wait for the current generation to finish/).first().waitFor();
	assert.equal(created,null);
	assert.equal(await page.locator('#chat-input').innerText(),'First local message');
	pendingPrepare=null;
	await page.locator('#send-message-button').click();
	for(let n=0;n<100&&!pendingPrepare;n++) await page.waitForTimeout(50);
	assert.ok(pendingPrepare,'User can retry after the conflict');
	await pendingPrepare.fulfill({json:{ready:true}});
	await page.waitForURL('**/c/new-web-test');
	assert.ok(created);
	assert.deepEqual(errors, []);
	console.log('PASS: legacy web search, per-chat navigation, explicit removal, reload, isolation and first-turn persistence');
} finally {
	await browser.close();
	server.close();
}
