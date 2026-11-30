import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv(process.env.TEST_BUILD ?? 'build', {single: true}));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const base = 'http://127.0.0.1:' + server.address().port;
const browser = await chromium.launch({executablePath:process.env.TEST_BROWSER});
const model = 'local/mobile-fixture';
function snapshot(id, content, done = true) {
	const user = { id:'u-'+id, role:'user', parentId:null, content:'Question '+id, childrenIds:['a-'+id] };
	const assistant = { id:'a-'+id, role:'assistant', model, parentId:user.id, childrenIds:[], content, done };
	return {id,chat:{title:id,models:[model],history:{currentId:assistant.id,messages:{[user.id]:user,[assistant.id]:assistant}}}};
}
try {
	const page = await browser.newPage({viewport:{width:1440,height:900}});
	page.setDefaultTimeout(8000);
	await installMobileOfflineApi(page);
	const errors = [];
	page.on('pageerror', e => errors.push(e.message));
	let socket;
	await page.routeWebSocket('**/ws/socket.io/**', ws => {
		ws.send('0'+JSON.stringify({sid:'engine',upgrades:[],pingInterval:60000,pingTimeout:20000,maxPayload:1000000}));
		ws.onMessage(data => { if (String(data).startsWith('40')) {socket = ws; ws.send('40{"sid":"session"}');} });
	});
	const send = (chat_id,message_id,type,data) => socket.send('42'+JSON.stringify(['events',{chat_id,message_id,data:{type,data}}]));
	await page.route('**/api/config', r => r.fulfill({json:{name:'Neve AI',version:'3.5.45',default_models:model,
		features:{auth:false,enable_websocket:true,enable_code_execution:true}}}));
	const chats = ['live','other','new-art','cold'].map(id => ({id,title:id,updated_at:1700000000}));
	await page.route('**/api/v1/chats/?**', r => r.fulfill({json:chats}));
	await page.route('**/api/v1/chats/other', r => r.fulfill({json:snapshot('other','Other answer')}));
	const go = id => page.locator('a[href="/c/'+id+'"]:visible').first().click();
	const other = page.locator('#message-a-other:visible');
	const tasks = new Set(['task-visible','task-peer']);
	await page.route('**/api/tasks/chat/*', r => r.fulfill({json:{task_ids:r.request().url().endsWith('/live')?[...tasks]:[]}}));
	let historyGate, reading, release;
	await page.route('**/api/v1/chats/live', async r => {
		const v = snapshot('live','Starting the export',false);
		const h = v.chat.history;
		h.messages['u-live'].childrenIds.push('peer');
		h.messages.peer = {...h.messages['a-live'],id:'peer',content:'Working on the other answer'};
		if (r.request().method() === 'GET' && historyGate) {reading(); await historyGate;}
		await r.fulfill({json:v});
	});
	const submissions = [];
	await page.route('**/api/chat/completions', r => {
		submissions.push(r.request().postDataJSON());
		return r.fulfill({json:{task_id:'task-'+submissions.length}});
	});
	await page.goto(base+'/c/live');
	const live = page.locator('#message-a-live:visible');
	await live.waitFor();
	await go('other');
	await other.waitFor();
	await page.evaluate(() => sessionStorage.setItem('chat-queue-live',JSON.stringify([{id:'next',prompt:'Only after both replies',files:[]}])));
	historyGate = new Promise(resolve => release=resolve);
	const requested = new Promise(resolve => reading=resolve);
	await go('live');
	await requested;
	try {
		await live.waitFor();
		const file = {id:'fixture-file',name:'audit-results.txt',type:'file',generated:true,size:25,url:'/api/v1/files/fixture-file/content'};
		send('live','a-live','chat:message:files',{files:[file]});
		await live.getByText(file.name,{exact:true}).first().waitFor();
		tasks.delete('task-visible');
		send('live','a-live','chat:completion',{content:'First completed',done:true});
		await live.getByText('First completed',{exact:false}).first().waitFor();
	} finally {release(); historyGate = null;}
	await page.waitForFunction(() => !document.querySelector('#messages-container [inert], .chat-composer-overlay[inert]') &&
		!sessionStorage.getItem('chat-queue-live'));
	await live.getByText('audit-results.txt',{exact:true}).first().waitFor();
	await page.getByRole('button',{name:/^(Parar|Stop)$/}).waitFor();
	assert.equal(submissions.length,0,'queued prompt was sent with an active sibling');
	// Deliberately keep the terminal task in the registry until after the event.
	const taskRead = page.waitForResponse(r => r.url().endsWith('/api/tasks/chat/live'));
	send('live','peer','chat:completion',{content:'Peer completed',done:true});
	await taskRead;
	assert.equal(submissions.length,0,'queued prompt was sent before final task cleanup');
	tasks.clear();
	const queued = await page.waitForResponse(r => r.url().endsWith('/api/chat/completions'));
	assert.match(queued.request().postData(),/Only after both replies/);
	assert.equal(submissions.length,1);
	console.log('PASS: generated file survives revalidation; sibling and final cleanup gate a single queued send');

	let created;
	await page.route('**/api/v1/chats/new', r => {
		created = r.request().postDataJSON().chat;
		return r.fulfill({json:{id:'new-art',chat:created}});
	});
	const html = '```html\n<!doctype html><html><body>Preview</body></html>\n```';
	await page.route('**/api/v1/chats/new-art', r => {
		if (r.request().method() === 'POST') created = {...created,...r.request().postDataJSON().chat};
		return r.fulfill({json:{id:'new-art',chat:created}});
	});
	await page.goto(base+'/?model='+encodeURIComponent(model));
	await page.locator('#chat-input').fill('Make an artifact');
	const firstSend = page.waitForRequest(r => r.url().endsWith('/api/chat/completions'));
	await page.locator('#chat-input').press('Enter');
	const msg = (await firstSend).postDataJSON().id;
	const saved = page.waitForResponse(r => r.url().endsWith('/api/v1/chats/new-art') && r.request().method()==='POST' &&
		r.request().postDataJSON().chat.history?.messages[msg]?.done===true);
	send('new-art',msg,'chat:completion',{content:html,done:true});
	await saved;
	const panel = page.locator('#artifacts-container:visible');
	await page.locator('[data-artifact-open]:visible').first().click();
	await panel.waitFor();
	await go('other');
	await other.waitFor();
	assert.equal(await panel.count(),0);
	await go('new-art');
	await panel.waitFor();
	await panel.locator('[data-window-close]').click();
	await panel.waitFor({state:'hidden'});
	await go('other');
	await other.waitFor();
	await go('new-art');
	await page.locator('[data-artifact-open]:visible').first().waitFor();
	assert.equal(await panel.count(),0,'explicitly closed artifact must remain closed');
	console.log('PASS: artifact from first home-route reply restores only in its own chat and respects explicit close');

	let releaseCold;
	const coldGate = new Promise(resolve => releaseCold = resolve);
	const coldRead = page.waitForRequest(r => r.url().endsWith('/api/v1/chats/cold'));
	await page.route('**/api/v1/chats/cold', async r => {
		await coldGate;
		return r.fulfill({json:snapshot('cold','Text before completion',false)});
	});
	let coldReads = 0;
	await page.route('**/api/tasks/chat/cold', r => r.fulfill({json:{task_ids:++coldReads <= 3 ? ['finishing'] : []}}));
	await go('cold');
	await coldRead;
	const afterTerminal = page.waitForResponse(r => r.url().endsWith('/api/tasks/chat/cold') && coldReads > 3);
	const file = {id:'cold-file',name:'cold-export.txt',type:'file',generated:true,size:12,url:'/api/v1/files/cold-file/content'};
	try {
		send('cold','a-cold','files',{files:[file]});
		send('cold','a-cold','files',{files:[file]});
		send('cold','a-cold','chat:completion',{done:true});
		// Wait for the page to consume the frames before releasing the older history.
		await page.waitForTimeout(80);
	} finally {releaseCold();}
	await afterTerminal;
	const cold = page.locator('#message-a-cold:visible');
	await cold.getByText('Text before completion',{exact:false}).first().waitFor();
	assert.equal(await cold.getByText(file.name,{exact:true}).count(),1);
	assert.deepEqual(errors,[]);
	console.log('PASS: cold history retains a single incremental attachment and releases the final stale task without a queued send');
} finally {await browser.close(); server.close();}
