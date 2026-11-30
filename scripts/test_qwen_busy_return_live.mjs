import assert from 'node:assert/strict';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';

const base = 'http://127.0.0.1:8080';
const browser = await chromium.launch();
const page = await browser.newPage({viewport:{width:1440,height:900}});
const api = async (path,opts) => {const res = await page.request.fetch(base+path,opts);assert(res.ok(),path+' '+res.status());return res.json();};
const qwen = 'local/Qwen3.5-9B-UD-Q4_K_XL';
const question = 'Conte uma história';
let id, replyId, done=false, length=0, refused=0, requests=0;
const errors=[];
page.on('pageerror', e=>errors.push(e.message));
const cdp=await page.context().newCDPSession(page);
async function profile(run) {
	await cdp.send('Profiler.enable'); await cdp.send('Profiler.start');
	const start=performance.now();await run();const elapsed=Math.round(performance.now()-start);
	const {profile:p}=await cdp.send('Profiler.stop');
	const byId=new Map(p.nodes.map(n=>[n.id,n.callFrame])), totals=new Map();
	for(let i=0;i<p.samples.length;i++){
		const f=byId.get(p.samples[i]);const name=(f.functionName||'anonymous')+' '+f.url.split('/').at(-1)+':'+f.lineNumber+':'+f.columnNumber;
		totals.set(name,(totals.get(name)||0)+p.timeDeltas[i]/1000);
	}
	console.log(JSON.stringify({elapsed,chars:length,top:[...totals].sort((a,b)=>b[1]-a[1]).slice(0,8).map(([name,ms])=>[name,Math.round(ms)])}));
}
try {
	if(process.env.TEST_SAVED_CHAT){
		const saved=process.env.TEST_SAVED_CHAT;
		const history=(await api('/api/v1/chats/'+saved)).chat.history;
		length=history.messages[history.currentId].content.length;
		await page.goto(base);
		await page.locator('#chat-input').waitFor();
		await profile(async()=>{
			await page.locator('a[href="/c/'+saved+'"]:visible').first().click();
			await page.locator('#message-'+history.currentId+' .reasoning-header:visible').waitFor();
		});
	} else {
	assert.deepEqual((await api('/api/tasks')).tasks,[]);
	const before=(await api('/llamacpp/models/loaded')).models;
	assert(!before.length || before[0]?.id===qwen,'Do not replace another loaded model');
	await page.addInitScript(()=>{
		localStorage.setItem('neveai.language','pt-BR');
		localStorage.setItem('neveai.reasoningLevel','3');
		localStorage.setItem('llamacpp_load_context','65536');
		localStorage.setItem('llamacpp_cache_type','q8_0');
		localStorage.setItem('llamacpp_load_vision','no');
	});
	await page.route('**/api/v1/users/user/settings/update',r=>r.fulfill({json:{}}));
	page.on('response',async res=>{
		const path=new URL(res.url()).pathname;
		if(path==='/api/v1/chats/new' && res.ok()) id=(await res.json()).id;
		if(res.status()===409) refused++;
		if(path==='/api/chat/completions') requests++;
	});
	page.on('websocket',ws=>ws.on('framereceived',({payload})=>{
		if(typeof payload!=='string'||!payload.startsWith('42['))return;
		const [kind,event]=JSON.parse(payload.slice(2));if(kind!=='events'||event.chat_id!==id||event.data?.type!=='chat:completion')return;
		if(event.data.data.content){replyId=event.message_id;length=event.data.data.content.length;}
		done ||= !!event.data.data.done;
	}));
	await page.goto(base+'/?models='+encodeURIComponent(qwen));
	await page.locator('#chat-input').fill(question);
	await page.locator('#send-message-button').click();
	const until=Date.now()+90000;
	while(!replyId && Date.now()<until)await page.waitForTimeout(100);
	assert(id&&replyId&&!done,'First request must be streaming');
	const loaded=(await api('/llamacpp/models/loaded')).models[0];
	assert.equal(loaded.id,qwen);
	const target=Number(process.env.TEST_REASONING_CHARS||1000);
	while(length<target&&!done&&Date.now()<until)await page.waitForTimeout(100);
	assert(!done,'Generation already completed; do not attempt to switch models');
	await page.route('**/api/chat/prepare-local', async r=>{
		if(!(await api('/api/tasks/chat/'+id)).task_ids?.length) return r.abort();
		return r.continue();
	});
	const returns=Number(process.env.TEST_RETURNS??1);
	for (let attempt=0;attempt<returns;attempt++) {
	await page.locator('#sidebar-new-chat-button:visible').first().click();
	await page.locator('#model-selector-0-button').click();
	await page.locator('#model-search-input').fill('Bonsai');
	await page.locator('[data-model-selector-row]').filter({hasText:/27B/i}).first().click();
	await page.locator('#chat-input').fill(question);
	await page.locator('#send-message-button').click();
	await page.getByText('Aguarde a geração atual terminar.',{exact:true}).first().waitFor({timeout:5000});
	assert.equal(new URL(page.url()).pathname,'/');
	assert.equal(done,false);
	const back=page.locator('a[href="/c/'+id+'"]:visible').first();
	await profile(async()=>{
		await back.click();
		await page.waitForFunction(({replyId,question})=>document.getElementById('message-'+replyId)?.checkVisibility({visibilityProperty:true})&&
			[...document.querySelectorAll('.chat-user-content')].some(e=>e.textContent===question),{replyId,question});
	});
	assert.equal(await page.locator('[aria-hidden="true"] .reasoning-text *').count(),0);
	}
	console.log({refused,requests,model:(await api('/llamacpp/models/loaded')).models[0].id});
	assert.equal(refused,returns);
	assert.equal(requests,1);assert.equal((await api('/llamacpp/models/loaded')).models[0].loaded_at,loaded.loaded_at);assert.deepEqual(errors,[]);
	}
} finally {
	try { if(id) {
		for(const task of (await api('/api/tasks/chat/'+id)).task_ids??[])await api('/api/tasks/stop/'+task,{method:'POST'});
		for(let i=0;i<100&&(await api('/api/tasks/chat/'+id)).task_ids?.length;i++)await page.waitForTimeout(100);
		assert(!(await api('/api/tasks/chat/'+id)).task_ids?.length);
		await api('/api/v1/chats/'+id,{method:'DELETE'});
	} } finally {await browser.close();}
}
