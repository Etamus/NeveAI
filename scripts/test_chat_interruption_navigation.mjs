import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

// Serve only the test frontend. All chat, task and runtime APIs are offline fixtures.
const server = createServer(sirv(process.env.TEST_BUILD ?? 'build', { single: true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch({ executablePath: process.env.TEST_BROWSER });
try {
	const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, locale: 'pt-BR' });
	const errors = [];
	page.on('pageerror', err => errors.push(err.message));
	page.setDefaultTimeout(12000);
	await installMobileOfflineApi(page);
	const model = 'local/mobile-fixture';
	let socket;
	await page.routeWebSocket('**/ws/socket.io/**', ws => {
		ws.send('0' + JSON.stringify({sid:'engine',upgrades:[],pingInterval:60000,pingTimeout:20000,maxPayload:1000000}));
		ws.onMessage(data => {
			if (String(data).startsWith('40')) { socket = ws; ws.send('40{"sid":"fixture"}'); }
		});
	});
	await page.route('**/api/config', r => r.fulfill({json:{name:'Neve AI',version:'3.5.45',
		default_models:model,features:{auth:false,enable_websocket:true}}}));
	const block = done => '<details type="reasoning" done="' + done + '" duration="1">\n<summary>Pensando...</summary>\n&gt; Parcial\n</details>\n';
	const cases = [
		['repair', null, '', [{action:'artifact_edit', step:1, description:'Read excerpt.', done:true}], 'Edição interrompida.'],
		['video', 'video_generation', '', [], 'Criação interrompida.'],
		['file', 'file_generation', '', [{action:'file_generation',done:false}], 'Preparação interrompida.'],
		['web', 'web_search', '', [{action:'web_search',done:false}], 'Busca interrompida.'],
		['deep', 'deep_search', '', [{action:'web_search_queries_generated',deep_search:true,done:false}], 'Pesquisa interrompida.'],
		['lesson', 'guided_learning', block(false), [], 'Explicação interrompida.'],
		['llm', null, block(false), [], 'Raciocínio interrompido.'],
		['closed', 'guided_learning', block(true) + 'Resposta', [], null],
		['selected', 'web_search', 'Resposta', [], null]
	];
	const chats = new Map();
	for (const [id, native, content, statusHistory] of [...cases, ['away', null, 'Outro chat', []],
		['failure', 'web_search', '', [{action:'web_search',done:false}]]]) {
		const ask = { id:'ask', role:'user', parentId:null, content:id, childrenIds:['reply'], composerIntegration:{native,tools:[]}, guided_learning:native==='guided_learning' };
		const reply = { id:'reply', role:'assistant', parentId:'ask', childrenIds:[], content, statusHistory, model, done:id==='away' };
		if (id==='repair') reply.artifact_edit = true;
		if (id==='llm') reply.usage={prompt_tokens:25,predicted_n:60,predicted_per_second:32,context_window:8192};
		chats.set(id, { id, title:id, updated_at:1700000000, chat:{models:[model],history:{currentId:'reply',messages:{ask,reply}}} });
	}
	const handoff=structuredClone(chats.get('llm'));
	handoff.id=handoff.title='handoff';
	const turns=handoff.chat.history.messages;
	turns.previous={...turns.reply,id:'previous',parentId:null,childrenIds:['ask'],done:true};
	turns.ask.content='handoff';
	turns.ask.parentId='previous';
	turns.reply.usage={prompt_tokens:0,context_window:32768};
	chats.set('handoff',handoff);
	await page.route('**/api/v1/chats/?**', r => r.fulfill({json:[...chats.values()]}));
	await page.route(/\/api\/v1\/chats\/[^/?]+$/, r => {
		const chat = chats.get(new URL(r.request().url()).pathname.split('/').at(-1));
		return chat ? r.fulfill({json:chat}) : r.fallback();
	});
	await page.route('**/api/tasks/chat/*', r => {
		const id = r.request().url().split('/').at(-1);
		return r.fulfill({json:{task_ids:chats.get(id).chat.history.messages.reply.done ? [] : [id]}});
	});
	const stops = [];
	await page.route('**/api/tasks/stop/*', r => {
		const id = r.request().url().split('/').at(-1);
		stops.push(id);
		Object.assign(chats.get(id).chat.history.messages.reply, {done:true,generationInterrupted:true});
		return r.fulfill({json:{status:true}});
	});
	const home = 'http://127.0.0.1:' + server.address().port;
	const visit = async id => {
		await page.locator('a[href="/c/' + id + '"]:visible').first().click();
		await page.waitForURL('**/c/' + id);
		await page.locator('#message-ask').getByText(id, {exact:true}).waitFor();
		await page.locator('#message-input-container:visible').first().waitFor();
	};
	const reply = page.locator('#message-reply');
	const verify = async label => {
		await reply.waitFor();
		if (label) await reply.getByText(label, {exact:true}).waitFor();
		else assert.doesNotMatch(await reply.innerText(), /interrompid[ao]/i);
		assert.equal(await reply.locator('.shimmer:visible').count(), 0);
	};
	await page.goto(home + '/c/away');
	for (const [id, , , , label] of cases) {
		await visit(id);
		await visit('away');
		await visit(id);
		await page.getByRole('button', {name:/^(Parar|Stop)$/}).click();
		await verify(label);
		await visit('away');
		await verify(null);
		await visit(id);
		await verify(label);
		if (id==='llm') {
			const meter=page.locator('[data-token-usage-trigger]:visible');
			await meter.click();
			await page.locator('[data-token-usage-popup]').getByText('32',{exact:true}).waitFor();
			await meter.click();
		}
	}
	assert.deepEqual(stops, cases.map(([id]) => id));
	await visit('handoff');
	await page.locator('[data-token-usage-trigger]:visible').click();
	const popup=page.locator('[data-token-usage-popup]');
	await popup.getByText('32',{exact:true}).waitFor();
	socket.send('42'+JSON.stringify(['events',{chat_id:'handoff',message_id:'reply',data:{
		type:'chat:completion',data:{usage:{prompt_tokens:77,predicted_n:8,predicted_per_second:45,context_window:32768}}
	}}]));
	await popup.getByText('45',{exact:true}).waitFor();
	await popup.getByText('77',{exact:true}).waitFor();
	await page.locator('[data-token-usage-trigger]:visible').click();
	await visit('failure');
	await page.getByRole('button', {name:/^(Parar|Stop)$/}).waitFor();
	const send = (type, data) => socket.send('42' + JSON.stringify(['events',
		{chat_id:'failure',message_id:'reply',data:{type,data}}]));
	send('chat:message:error', {error:{content:'Fixture failure'}});
	send('chat:tasks:cancel');
	await reply.getByText('Fixture failure', {exact:false}).first().waitFor();
	await page.getByRole('button', {name:/^(Parar|Stop)$/}).waitFor({state:'hidden'});
	assert.doesNotMatch(await reply.innerText(), /interrompid[ao]/i);

	await page.evaluate(() => localStorage.setItem('neveai.language', 'en-US'));
	await page.goto(home + '/c/away');
	for (const [id, text] of Object.entries({video:'Creation',file:'Preparation',web:'Search',deep:'Research',
		lesson:'Explanation',llm:'Reasoning',repair:'File edit'})) {
		await visit(id);
		await verify(text + ' interrupted.');
	}
	assert.deepEqual(errors, []);
	console.log('PASS: stop after navigating back, PT/EN labels, closed reasoning, exception cleanup, reload from history, isolated chat');
} finally {
	await browser.close();
	server.close();
}
