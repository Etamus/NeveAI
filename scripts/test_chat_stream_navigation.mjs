import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

// The default backend persists the final answer, not every intermediate token.
const server = createServer(sirv('build', { single: true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch({executablePath:process.env.TEST_BROWSER});
try {
	const page = await browser.newPage();
	await installMobileOfflineApi(page);
	const errors = [];
	page.on('pageerror', e => errors.push(e.message));
	let socket;
	await page.routeWebSocket('**/ws/socket.io/**', client => {
		socket = client;
		client.send('0' + JSON.stringify({sid:'engine',upgrades:[],pingInterval:60000,pingTimeout:20000,maxPayload:1000000}));
		client.onMessage(data => { if (String(data).startsWith('40')) client.send('40{"sid":"session"}'); });
	});
	const send = (content, done=false) => socket.send('42' + JSON.stringify(['events',{chat_id:'live',message_id:'a-live',data:{type:'chat:completion',data:{content,done}}}]));
	const model = 'local/mobile-fixture';
	await page.route('**/api/config', r => r.fulfill({json:{name:'Neve AI',version:'3.5.45',default_models:model,features:{auth:false,enable_websocket:true}}}));
	const chats = ['live','other'].map(id => ({id,title:id,updated_at:1700000000}));
	await page.route('**/api/v1/chats/?**', r => r.fulfill({json:chats}));
	let historyGate, taskGate, onHistoryRequest, persisted = '', finished = false;
	for (const {id} of chats) {
		await page.route('**/api/v1/chats/' + id, async r => {
			const answer = id === 'live' ? persisted : 'Another answer';
			const done = id !== 'live' || finished;
			if (id === 'live') { onHistoryRequest?.(); await historyGate; }
			await r.fulfill({json:{id,chat:{title:id,models:[model],history:{currentId:'a-'+id,messages:{
				['u-'+id]:{id:'u-'+id,role:'user',content:'Unique question: '+id,parentId:null,childrenIds:['a-'+id]},
				['a-'+id]:{id:'a-'+id,role:'assistant',model,parentId:'u-'+id,childrenIds:[],content:answer,done}
			}}}}});
		});
	}
	await page.route('**/api/tasks/chat/**', async r => {
		const live = r.request().url().endsWith('/live');
		if (live) await taskGate;
		await r.fulfill({json:{task_ids:live && !finished ? ['running'] : []}});
	});
	const reason = '<details type="reasoning" done="true" duration="23">\n<summary>Thought for 23 seconds</summary>\n' +
		'> One **repeated** reasoning line with a short calculation.\n>\n'.repeat(900) + '</details>\n';
	const user = page.locator('#message-u-live .chat-user-content:visible');
	const assistant = page.locator('#message-a-live:visible');
	const link = id => page.locator('a[href="/c/'+id+'"]:visible').first();
	await page.goto('http://127.0.0.1:'+server.address().port+'/c/live');
	await user.waitFor();
	send(reason + 'Old content');
	await assistant.getByText('Old content', {exact:false}).first().waitFor();
	await link('other').click();
	await page.locator('#message-a-other:visible').waitFor();
	send(reason + 'While away');
	let releaseHistory, releaseTasks;
	historyGate = new Promise(resolve => releaseHistory=resolve);
	taskGate = new Promise(resolve => releaseTasks=resolve);
	if (process.env.TEST_FAST_TASKS) releaseTasks();
	const requested = new Promise(resolve => onHistoryRequest=resolve);
	await link('live').click();
	await requested;
	try {
		await user.waitFor({timeout:2000});
		assert.equal(await user.innerText(), 'Unique question: live');
		await assistant.getByText('While away', {exact:false}).first().waitFor({timeout:2000})
			.catch(async error => { console.error('Returned transcript:', await page.locator('#messages-container').innerText(), errors); throw error; });
		send(reason + 'During history read');
		await assistant.getByText('During history read', {exact:false}).first().waitFor({timeout:2000});
	} finally { releaseHistory(); }
	try {
		await user.waitFor({timeout:2000});
		assert.equal(await user.innerText(), 'Unique question: live');
		await assistant.getByText('During history read', {exact:false}).first().waitFor({timeout:2000});
	} finally { releaseTasks(); }
	send(reason + 'Continues normally');
	await assistant.getByText('Continues normally', {exact:false}).first().waitFor();
	const header = assistant.locator('.reasoning-header');
	assert.equal(await header.getAttribute('aria-expanded'),'false');
	assert.equal(await assistant.locator('.reasoning-text *').count(),0,'closed reasoning must not render its body');
	await header.click();
	const thought = assistant.locator('.reasoning-text [dir="auto"]');
	await thought.waitFor();
	assert.equal((await thought.textContent()).split('**repeated**').length - 1, 900);
	assert.equal(await thought.locator('*').count(), 0);
	await header.click();
	await page.waitForFunction(()=>!document.querySelector('#message-a-live .reasoning-text *'));
	await link('other').click();
	await page.locator('#message-a-other:visible').waitFor();
	persisted = reason + 'Saved final answer';
	finished = true;
	send(persisted, true);
	await link('live').click();
	await assistant.getByText('Saved final answer', {exact:false}).first().waitFor();
	await page.waitForTimeout(350);
	assert((await assistant.innerText()).includes('Saved final answer'));
	assert.equal(await user.innerText(), 'Unique question: live');
	assert.deepEqual(errors, []);
	console.log('PASS: history read race, visible before task lookup, live continuation, offscreen completion and user text.');
} finally { await browser.close(); server.close(); }
