import assert from 'node:assert/strict';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';

// Opt-in local GPU smoke test. Never load/swap models or modify an existing chat.
const base = 'http://127.0.0.1:8080';
const browser = await chromium.launch();
const page = await browser.newPage({viewport:{width:1440,height:900}});
const api = async (path, options) => {
	const res = await page.request.fetch(base + path, options);
	assert(res.ok(), path + ': ' + res.status());
	return res.json();
};
let id;
try {
	assert.deepEqual((await api('/api/tasks')).tasks, [], 'Backend must be idle');
	const model = (await api('/llamacpp/models/loaded')).models[0]?.id;
	assert(model, 'An already-loaded model is required');
	const question = 'Conte uma história sobre a restauração de um cinema antigo. Escreva doze parágrafos.';
	const messages = {
		u:{id:'u',role:'user',content:'Olá',parentId:null,childrenIds:['a']},
		a:{id:'a',role:'assistant',model,content:'Olá!',done:true,parentId:'u',childrenIds:[]}
	};
	id = (await api('/api/v1/chats/new',{method:'POST',data:{chat:{title:'Teste de navegação durante geração',models:[model],
		history:{currentId:'a',messages},messages:Object.values(messages)}}})).id;
	let liveId, lastContent = '', done = false;
	page.on('websocket', ws => ws.on('framereceived', ({payload}) => {
		if (typeof payload !== 'string' || !payload.startsWith('42')) return;
		const [kind, event] = JSON.parse(payload.slice(2));
		if (kind === 'events' && event.chat_id === id && event.data?.type === 'chat:completion') {
			if (event.data.data.content) { liveId = event.message_id; lastContent = event.data.data.content; }
			if (event.data.data.done) done = true;
		}
	}));
	await page.route('**/api/chat/completions', r => {
		const body = r.request().postDataJSON();
		return r.continue({postData:JSON.stringify({...body,params:{...body.params,max_tokens:1100}})});
	});
	await page.goto(base+'/c/'+id);
	await page.locator('#chat-input').fill(question);
	await page.locator('#send-message-button').click();
	const until = Date.now()+60000;
	while (!done && lastContent.length < 150 && Date.now()<until) await page.waitForTimeout(75);
	assert(liveId && !done,'Expected a live reply');
	await page.locator('a[href^="/c/"]:visible').filter({hasNotText:'Teste de navegação durante geração'}).evaluateAll((links,id)=>{
		const link = links.find(e => e.pathname !== '/c/'+id);
		if (!link) throw Error('A second chat is required for the navigation test');
		link.click();
	}, id);
	await page.waitForFunction(id => !location.pathname.endsWith(id) && document.querySelector('.chat-user-content')?.checkVisibility({visibilityProperty:true}),id);
	const row = page.locator('#message-'+liveId+':visible');
	const beforeReturn = Date.now();
	await page.locator('a[href="/c/'+id+'"]:visible').first().click();
	await page.waitForFunction(q=>[...document.querySelectorAll('.chat-user-content')].some(e=>e.textContent.includes(q)&&e.checkVisibility({visibilityProperty:true})),question);
	await row.waitFor();
	const elapsed = Date.now()-beforeReturn;
	const initial = await row.innerText();
	assert(initial.trim(), 'Visible assistant must not be empty');
	await page.waitForFunction(({id,initial}) => {
		const row = document.getElementById('message-'+id);
		return row && row.innerText.trim() && row.innerText !== initial;
	},{id:liveId,initial},{timeout:45000});
	console.log(JSON.stringify({model,visibleOnReturnMs:elapsed,visibleQuestion:true,visibleReplyUpdated:true}));
} finally {
	try {
		if (id) {
			for (const task of (await api('/api/tasks/chat/'+id)).task_ids ?? []) await api('/api/tasks/stop/'+task,{method:'POST'});
			for (let i=0;i<50 && (await api('/api/tasks/chat/'+id)).task_ids?.length;i++) await page.waitForTimeout(100);
			assert(!(await api('/api/tasks/chat/'+id)).task_ids?.length);
			await api('/api/v1/chats/'+id,{method:'DELETE'});
		}
	} finally { await browser.close(); }
}
