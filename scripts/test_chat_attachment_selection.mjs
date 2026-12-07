import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', { single: true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
let browser;
try {
	browser = await chromium.launch();
	const page = await browser.newPage();
	await installMobileOfflineApi(page);
	const model = 'local/mobile-fixture';
	await page.route('**/api/config', r => r.fulfill({json: {
		name: 'Neve AI', version: '3.6.31', default_models: model, features: { auth: false, enable_websocket: true }
	}}));
	await page.routeWebSocket('**/ws/socket.io/**', ws => {
		ws.send('0' + JSON.stringify({sid:'test', upgrades:[], pingInterval:60000, pingTimeout:20000, maxPayload:1000000}));
		ws.onMessage(data => { if (String(data).startsWith('40')) ws.send('40{"sid":"fixture"}'); });
	});
	const shared = {id:'common', type:'file', name:'text.txt', content_type:'text/plain', size:24};
	const full = {...shared, context:'full', _contextManuallySet:true};
	const paste = {...shared, id:'clipboard', pastedText:true};
	const sibling = {...shared, id:'other-branch'};
	const record = {id:'attachment-test',chat:{models:[model],files:[shared, {...shared}, full, paste, sibling],history:{
		currentId:'answer', messages:{
			user:{id:'user',role:'user',parentId:null,childrenIds:['answer','alternate'],content:'Read these',files:[shared,full,paste]},
			answer:{id:'answer',role:'assistant',parentId:'user',childrenIds:[],content:'Done',done:true,model},
			alternate:{id:'alternate',role:'assistant',parentId:'user',childrenIds:[],content:'Other branch',done:true,model,files:[sibling]}
		}
	}}};
	await page.route('**/api/v1/chats/attachment-test', r => r.fulfill({json:record}));
	let committed;
	await page.route('**/api/v1/chats/attachment-test/snapshot', r => {
		committed = r.request().postDataJSON().chat;
		return r.fulfill({json:{id:record.id,title:'Attachment test',created_at:1,updated_at:2,archived:false,pinned:false,folder_id:null}});
	});
	await page.route('**/api/chat/completions', r => r.fulfill({json:{task_id:'test'}}));
	await page.goto('http://127.0.0.1:' + server.address().port + '/c/attachment-test');
	await page.locator('#message-answer:visible').waitFor();
	const sent = page.waitForRequest(req => new URL(req.url()).pathname === '/api/chat/completions');
	await page.locator('#chat-input').fill('Please continue');
	await page.locator('#chat-input').press('Enter');
	const request = (await sent).postDataJSON();
	assert.ok(committed, 'persist the chat before submitting inference');
	assert.equal('messages' in committed, false, 'do not send the transcript twice');
	assert.equal(committed.history.messages[request.id].role, 'assistant');
	assert.equal(committed.history.messages.alternate.files[0].id, sibling.id, 'keep the other branch on disk, but not in inference');
	assert.deepEqual(request.files, [shared, full, paste]);
	assert.equal(request.messages.find(m => m.role === 'user').files[0].id, paste.id, 'clipboard context remains attached to its original message');
	console.log('PASS: real submit preserves file variants and pasted text, excludes duplicates and files on another branch.');
} finally {
	await browser?.close();
	await new Promise(resolve => server.close(resolve));
}
