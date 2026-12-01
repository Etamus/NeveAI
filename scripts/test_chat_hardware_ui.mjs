import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', {single:true}));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch({executablePath:process.env.TEST_BROWSER});
try {
	const page = await browser.newPage({viewport:{width:1440,height:900},locale:'pt-BR'});
	page.setDefaultTimeout(10000);
	await installMobileOfflineApi(page);
	let socket;
	await page.routeWebSocket('**/ws/socket.io/**', ws => {
		ws.send('0' + JSON.stringify({sid:'engine',upgrades:[],pingInterval:60000,pingTimeout:20000,maxPayload:1000000}));
		ws.onMessage(data => { if (String(data).startsWith('40')) {socket=ws; ws.send('40{"sid":"fixture"}');} });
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
	const base = 'http://127.0.0.1:'+server.address().port;
	const model = 'local/mobile-fixture';
	const waiting = {action:'hardware_wait',hidden:true,done:false};
	await page.route('**/api/tasks/chat/wait-*', r=>r.fulfill({json:{task_ids:['active']}}));
	for(const native of ['llm','stable_diffusion','video_generation','model3d_generation','guided_learning','web_search','deep_search','file_generation','music_generation']){
		const id='wait-'+native;
		const video=native==='video_generation'?{video_generation_features:{video_generation:true},pending_video_admission:true}:{};
		await page.route('**/api/v1/chats/'+id,r=>r.fulfill({json:{id,chat:{models:[model],history:{currentId:'a',messages:{
			u:{id:'u',parentId:null,role:'user',childrenIds:['a'],content:'Teste',composerIntegration:{native}},
			a:{id:'a',parentId:'u',role:'assistant',childrenIds:[],model,content:'',done:false,context_window:8192,statusHistory:[waiting],...video}
		}}}}}));
		await page.goto(base+'/c/'+id);
		const row=page.locator('#message-a:visible');
		await row.getByText('Aguardando liberação...', {exact:true}).waitFor();
		assert.equal(await row.locator('.orbiting-spheres:visible').count(),1);
		assert.equal(await page.locator('[data-token-usage-trigger]:visible').count(),0);
		assert.equal(await row.getByText('Criando vídeo',{exact:true}).count(),0);
		socket.send('42'+JSON.stringify(['events',{chat_id:id,message_id:'a',data:{type:'status',data:{...waiting,done:true}}}]));
		await row.locator('[data-hardware-wait]').waitFor({state:'detached'});
		if(native==='llm')await page.locator('[data-token-usage-trigger]:visible').first().waitFor();
		if(native==='video_generation')await row.getByText('Criando vídeo',{exact:true}).first().waitFor();
	}
	console.log('PASS: queue label, single spinner, hidden tokens, release, and video progress across chat modes');
	await page.route('**/llamacpp/media-state',r=>r.fulfill({json:{epoch:'active-media',revision:1,busy:true,standalone_media_active:true,loaded_models:[]}}));
	await page.goto(base+'/?model='+model);
	const input=page.locator('#chat-input');
	await input.fill('Preserve this draft');await input.press('Enter');
	await page.getByText('Aguarde a geração atual terminar.',{exact:true}).first().waitFor();
	assert((await input.innerText()).includes('Preserve this draft'));
	assert.equal(new URL(page.url()).pathname,'/');
	console.log('PASS: busy standalone generation shows the toast and preserves the new-chat draft');
} finally { await browser.close(); server.close(); }
