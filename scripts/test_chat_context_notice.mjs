import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', { single: true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch({executablePath:process.env.TEST_BROWSER});
const arcFill = el => 1 - Number(el.getAttribute('stroke-dashoffset')) / Number(el.getAttribute('stroke-dasharray'));
async function verifySplit(popup, indicator, free, shared) {
	for (const arc of await indicator.locator('[data-token-remaining-arc], [data-token-shared-arc]').all()) {
		assert(await arc.evaluate(el => {
			const matrix = el.getScreenCTM();
			const start = el.getPointAtLength(0).matrixTransform(matrix);
			const quarter = el.getPointAtLength(el.getTotalLength() / 4).matrixTransform(matrix);
			return quarter.x < start.x && quarter.y > start.y;
		}), 'both fills must run from twelve to nine o’clock, leaving the right side empty first');
	}
	const solid = await indicator.locator('[data-token-remaining-arc]').evaluate(arcFill);
	const blueEnd = await indicator.locator('[data-token-shared-arc]').evaluate(arcFill);
	assert(Math.abs(solid - free) < 0.0001);
	assert(Math.abs(blueEnd - solid - shared) < 0.0001, 'blue must begin at the end of the remaining arc');
	const bar = await popup.locator('div[aria-hidden="true"]').evaluate(el => [...el.children].map(c => parseFloat(c.style.width)/100));
	assert(Math.abs(solid - bar[0]) < 0.0001 && Math.abs(blueEnd - solid - bar[1]) < 0.0001);
}
async function verifyMerged(popup, indicator, ratio, color) {
	assert.equal(await popup.locator('[data-token-shared-segment]').count(), 0);
	assert.equal(await indicator.locator('[data-token-shared-arc]').count(), 0);
	const fill = await popup.locator('div[aria-hidden="true"]').evaluate(el => ({
		width: parseFloat(el.firstElementChild.style.width), color: el.firstElementChild.style.backgroundColor
	}));
	assert(Math.abs(fill.width - (1-ratio)*100) < 0.01);
	assert.equal(fill.color, {'#6b7280':'','#f59e0b':'rgb(245, 158, 11)','#ef4444':'rgb(239, 68, 68)'}[color]);
	const ring = indicator.locator('[data-token-remaining-arc]');
	assert.equal(await ring.getAttribute('stroke'),color);
	const arc = await ring.evaluate(arcFill);
	assert(Math.abs(arc - fill.width / 100) < 0.0001);
	if (ratio === 1) assert.equal(await ring.getAttribute('stroke-linecap'), 'butt', 'empty ring must not show an endpoint dot');
}
try {
	const page = await browser.newPage({locale:'pt-BR'});
	await installMobileOfflineApi(page);
	const model = 'local/mobile-fixture';
	for (const [id, extra, expected, red] of [
		['legacy', {error:{content:'Opa! Houve um problema com a resposta.\nO tamanho do contexto foi excedido.'}}, 'Aumente o tamanho do contexto ou faça menos pedidos simultâneos.', false],
		['limit', {finish_reason:'context_limit'}, 'Aumente o tamanho do contexto ou faça menos pedidos simultâneos.', false],
		['empty', {content:'',finish_reason:'context_limit'}, 'O pedido ultrapassa', false],
		['length', {finish_reason:'length'}, 'A resposta atingiu o limite de tokens', false],
		['failure', {error:{content:'Unrelated failure'}}, 'Unrelated failure', true]
	]) {
		const others = id === 'length' ? 5794 : 400;
		const reply = {id:'reply',role:'assistant',parentId:'ask',childrenIds:[],model,done:true,content:'Texto preservado.',usage:{context_window:8192,total_tokens:350,last_shared_tokens:others},...extra};
		if (id === 'limit') reply.usage.peak_context_tokens = 8096;
		if (id === 'legacy') reply.usage.tokens_per_second = 12;
		else if (id !== 'failure') reply.usage.prompt_tokens = 15;
		await page.route('**/api/v1/chats/'+id, r => r.fulfill({json:{id,chat:{models:[model],history:{currentId:'reply',messages:{
			ask:{id:'ask',role:'user',parentId:null,childrenIds:['reply'],content:'Teste'},reply
		}}}}}));
		await page.goto('http://127.0.0.1:'+server.address().port+'/c/'+id);
		const row = page.locator('#message-reply:visible');
		await row.getByText(expected,{exact:false}).first().waitFor({timeout:5000});
		assert.equal(await row.locator('[class*="bg-red-600/10"]').count(),red ? 1 : 0);
		assert(!(await row.innerText()).includes('Opa!'));
		if (reply.content) assert((await row.innerText()).includes(reply.content));
		if (id === 'failure') {
			assert.equal(await page.locator('[data-token-usage-trigger]').count(),0,'total and capacity alone must not show the indicator');
			continue;
		}
		const button = page.locator('button[data-token-usage-trigger]:visible').first();
		if (id === 'legacy') {
			await button.hover();
			await page.getByRole('tooltip').filter({hasText:'Uso restante · 0%'}).waitFor();
			assert.equal(await page.locator('[data-token-usage-popup]').count(),0);
			assert.equal(await button.evaluate(el => getComputedStyle(el).backgroundColor),'rgba(0, 0, 0, 0)');
		}
		await button.click();
		const meter = page.locator('[data-token-usage-popup]:visible');
		const cutoff = ['limit','legacy'].includes(id);
		await meter.getByText(id === 'legacy' ? 'Tokens/s' : 'Entrada',{exact:true}).waitFor();
		assert.equal(await meter.getByText(id === 'legacy' ? 'Entrada' : 'Tokens/s',{exact:true}).count(),0);
		await meter.getByText(cutoff ? '0%' : '96%',{exact:true}).waitFor({timeout:4000});
		await verifyMerged(meter,page.locator('[data-token-usage-trigger]:visible').first(),
			cutoff ? 1 : 350/8192, cutoff ? '#ef4444' : '#6b7280');
		const value = meter.getByText((cutoff ? '8.2K' : '350') + ' / 8.2K',{exact:true});
		const barColor = await meter.locator('div[aria-hidden="true"]').evaluate(el=>getComputedStyle(el.firstElementChild).backgroundColor);
		const muted = await meter.getByText('Contexto',{exact:true}).evaluate(el=>getComputedStyle(el).color);
		assert.equal(await value.evaluate(el=>getComputedStyle(el).color), muted);
		assert.notEqual(await value.locator('span').evaluate(el=>getComputedStyle(el).color), muted);
		assert.equal(await meter.getByText('Uso restante',{exact:true}).evaluate(el=>getComputedStyle(el.nextElementSibling).color),barColor);
		assert.equal(await meter.getByText('Compartilhado',{exact:true}).count(),0);
		if (id === 'legacy') {
			await page.mouse.move(1,1);
			await meter.getByText('Contexto',{exact:true}).click();
			assert.equal(await button.getAttribute('aria-expanded'),'true');
			await button.click();
			await meter.waitFor({state:'detached'});
			await button.press('Enter');
			await meter.waitFor();
			await page.keyboard.press('Escape');
			await meter.waitFor({state:'detached'});
			await button.click();
			await page.locator('#chat-input').click();
			await meter.waitFor({state:'detached'});
		}
	}
	console.log('PASS: legacy and persisted context limits, empty and partial replies, distinct output cutoff and unrelated errors.');
	let socket;
	await page.routeWebSocket('**/ws/socket.io/**', ws => {
		ws.send('0'+JSON.stringify({sid:'meter',upgrades:[],pingInterval:60000,pingTimeout:20000,maxPayload:1000000}));
		ws.onMessage(data => { if (String(data).startsWith('40')) {socket=ws; ws.send('40{"sid":"meter"}');} });
	});
	await page.route('**/api/config', r => r.fulfill({json:{name:'Neve AI',version:'3.5.45',default_models:model,features:{auth:false,enable_websocket:true}}}));
	await page.route('**/api/v1/chats/meter', r => r.fulfill({json:{id:'meter',chat:{models:[model],history:{currentId:'a',messages:{
		u:{id:'u',role:'user',parentId:null,childrenIds:['a'],content:'Teste'},
		a:{id:'a',role:'assistant',parentId:'u',childrenIds:[],model,done:false,content:'Resposta parcial',context_window:8192}
	}}}}}));
	await page.route('**/api/tasks/chat/meter', r => r.fulfill({json:{task_ids:['generating']}}));
	await page.route('**/api/v1/chats/?**', r => r.fulfill({json:['meter','peer'].map(id => ({id,title:id,updated_at:1700000000}))}));
	await page.route('**/api/v1/chats/peer', r => r.fulfill({json:{id:'peer',chat:{models:[model],history:{currentId:'pa',messages:{
		pu:{id:'pu',role:'user',parentId:null,childrenIds:['pa'],content:'Segundo teste'},
		pa:{id:'pa',role:'assistant',parentId:'pu',childrenIds:[],model,done:false,content:'Outra resposta',usage:{context_window:8192,total_tokens:400,prompt_tokens:22,tokens_per_second:99}}
	}}}}}));
	await page.route('**/api/tasks/chat/peer', r => r.fulfill({json:{task_ids:['running']}}));
	await page.goto('http://127.0.0.1:'+server.address().port+'/c/meter');
	const indicator = page.locator('[data-token-usage-trigger]:visible').first();
	const popup = page.locator('[data-token-usage-popup]:visible');
	await page.locator('#message-a:visible').waitFor();
	assert.equal(await indicator.count(),0);
	const send = (chat_id,data) => socket.send('42'+JSON.stringify(['events',{chat_id,message_id:chat_id==='peer'?'pa':'a',data:{type:'chat:completion',data}}]));
	const reading = (n, input=34, speed=180) => ({model,usage:{context_window:8192,total_tokens:n,prompt_tokens:input,tokens_per_second:speed}});
	send('meter',reading(300));
	await indicator.click();
	await popup.getByText('300 / 8.2K',{exact:true}).waitFor({timeout:1000});
	send('peer',reading(400,22,99));
	const shared = popup.getByText('Compartilhado',{exact:true});
	await shared.waitFor({timeout:1000});
	assert.equal(await popup.getByText('Este chat',{exact:true}).count(),0);
	const verify = async (own, remaining, amount = '400') => {
		await shared.waitFor({state:amount === null ? 'hidden' : 'visible'});
		await popup.getByText(own+' / 8.2K',{exact:true}).waitFor({timeout:6000});
		const lines = (await popup.innerText()).replace(/\s+/g,' ');
		assert.match(lines,/Uso restante.*Contexto.*Entrada.*34.*Tokens\/s.*180/);
		if (amount !== null) await popup.getByText(amount,{exact:true}).waitFor();
		assert.ok(lines.includes(remaining),lines);
	};
	await verify(300,'91%');
	assert.equal(await indicator.locator('svg circle').count(),3);
	await verifySplit(popup,indicator,1-700/8192,400/8192);
	send('peer',{done:true});
	send('meter',reading(320));
	await verify(320,'96%',null);
	await verifyMerged(popup,indicator,320/8192,'#6b7280');
	const usedColor = () => popup.getByText('Contexto',{exact:true}).evaluate(el=>getComputedStyle(el.nextElementSibling.firstElementChild).color);
	const remainingColor = () => popup.getByText('Uso restante',{exact:true}).evaluate(el=>getComputedStyle(el.nextElementSibling).color);
	const normalUsedColor = await usedColor();
	const fillColor = () => popup.locator('div[aria-hidden="true"]').evaluate(el=>getComputedStyle(el.firstElementChild).backgroundColor);
	assert.equal(await remainingColor(),await fillColor(),'the remaining percentage tracks the bar');
	send('peer',reading(400,22,99));
	await verify(320,'91%');
	send('meter',reading(350));
	await verify(350,'91%');
	await page.waitForTimeout(250);
	const bar = await popup.locator('div[aria-hidden="true"]').evaluate(track => {
		const used = track.firstElementChild;
		const shared = used.nextElementSibling;
		return {
			gap: Math.abs(used.getBoundingClientRect().right - shared.getBoundingClientRect().left),
			flatJoin: getComputedStyle(shared).borderTopLeftRadius === '0px' && getComputedStyle(used).borderTopRightRadius === '0px',
			blueShare: shared.getBoundingClientRect().width / track.getBoundingClientRect().width
		};
	});
	assert(bar.gap < 1 && bar.flatJoin);
	assert(Math.abs(bar.blueShare - 400/8192) < 0.001);
	if (process.env.TOKEN_METER_SCREENSHOT) await popup.screenshot({path:process.env.TOKEN_METER_SCREENSHOT});
	const track = popup.locator('div[aria-hidden="true"]');
	send('peer',reading(6554));
	for (const [own, color] of [[350,'#6b7280'],[1250,'#f59e0b'],[1638,'#ef4444']]) {
		send('meter',reading(own));
		await page.waitForFunction(({color}) => {
			const el = document.querySelector('[data-token-usage-trigger] circle[stroke-linecap]');
			return el?.getAttribute('stroke') === color;
		},{color},{timeout:6000});
		if (own > 350) assert.notEqual(await track.evaluate(el=>el.firstElementChild.style.backgroundColor),'');
		assert.equal(await usedColor(),normalUsedColor);
		assert.equal(await remainingColor(),await fillColor());
	}
	send('meter',{model,usage:{...reading(1638).usage,last_shared_tokens:6554},content:'Concluído',done:true});
	await verify('1.6K','80%',null);
	const before = await popup.boundingBox();
	send('peer',{done:true});
	await shared.waitFor({state:'hidden'});
	await popup.getByText('80%',{exact:true}).waitFor();
	await verifyMerged(popup,indicator,1638/8192,'#6b7280');
	assert.notEqual(await usedColor(),await fillColor(),'finishing the viewed reply restores normal text');
	const after = await popup.boundingBox();
	assert(Math.abs(after.height-before.height)<2);
	assert(Math.abs(after.y+after.height-before.y-before.height)<2,'popover should stay anchored');
	assert.match((await popup.innerText()).replace(/\s+/g,' '),/1\.6K \/ 8.2K.*Entrada.*34.*Tokens\/s.*180/);
	send('peer',reading(1200,22,99));
	await page.waitForTimeout(650);
	await verify('1.6K','80%',null);
	await page.locator('a[href="/c/peer"]:visible').first().click();
	await page.locator('#message-pa:visible').waitFor();
	await indicator.click();
	await popup.getByText('1.2K / 8.2K',{exact:true}).waitFor();
	assert.equal(await shared.count(),0);
	send('third',reading(200));
	await shared.waitFor();
	assert.match((await popup.innerText()).replace(/\s+/g,' '),/Contexto.*1\.2K \/ 8.2K.*Compartilhado.*200.*Entrada.*22.*Tokens\/s.*99/);
	await page.locator('#sidebar-new-chat-button:visible').first().click();
	await page.waitForURL('**/');
	await page.locator('[data-composer-root][data-ongoing="false"]:visible').first().waitFor();
	send('meter',reading(650));
	await page.waitForTimeout(650); // Peer measurements publish in 500 ms batches.
	assert.equal(await page.locator('[data-token-usage-trigger]').count(),0);
	await page.route('**/api/v1/chats/solo',r=>r.fulfill({json:{id:'solo',chat:{models:[model],history:{currentId:'solo-a',messages:{
		u:{id:'u',role:'user',parentId:null,childrenIds:['solo-a'],content:'Teste'},
		'solo-a':{id:'solo-a',role:'assistant',parentId:'u',model,childrenIds:[],content:'Pronto',done:true,usage:reading(100).usage}
	}}}}}));
	await page.goto('http://127.0.0.1:'+server.address().port+'/c/solo');
	await indicator.click();
	await popup.getByText('100 / 8.2K',{exact:true}).waitFor();
	send('third',reading(700));
	await page.waitForTimeout(650);
	assert.equal(await shared.count(),0);
	assert.equal(await indicator.locator('[data-token-shared-arc]').count(),0);
	await page.goto('http://127.0.0.1:'+server.address().port+'/c/meter');
	await page.locator('#message-a:visible').waitFor();
	send('peer',reading(3000));
	send('third',reading(1000));
	await page.waitForTimeout(650);
	assert.equal(await indicator.count(),0,'other chats alone must not reveal the indicator');
	send('meter',reading(2000));
	await indicator.click();
	await popup.getByText('4.0K',{exact:true}).waitFor();
	await verify('2.0K','27%','4.0K');
	await verifySplit(popup,indicator,1-6000/8192,4000/8192);
	send('peer',{done:true});
	await page.waitForFunction(() => {
		const blue = document.querySelector('[data-token-usage-popup] [data-token-shared-segment]');
		return blue && Math.abs(parseFloat(blue.style.width) - 100 * 1000/8192) < 0.01;
	}, undefined, {timeout:6000});
	await verify('2.0K','63%','1.0K');
	await verifySplit(popup,indicator,1-3000/8192,1000/8192);
	send('meter',reading(2100));
	await verify('2.1K','62%','1.0K');
	send('third',reading(1200));
	await popup.getByText('1.2K',{exact:true}).waitFor();
	await verify('2.1K','60%','1.2K');
	send('fourth',reading(200));
	await popup.getByText('1.4K',{exact:true}).waitFor();
	send('third',{done:true});
	send('fourth',{done:true});
	await indicator.locator('[data-token-shared-arc]').waitFor({state:'detached'});
	for (const own of [2100, 2300, 2800]) {
		send('meter',reading(own));
		await verify((own/1000).toFixed(1)+'K',Math.round(100*(1-own/8192))+'%',null);
		await verifyMerged(popup,indicator,own/8192,'#6b7280');
		assert.equal(await popup.locator('[data-token-held-segment]').count(),0);
	}
	assert.equal(await popup.getByText('Total processado',{exact:true}).count(),0);
	// The reported 17.6K is lifetime work, not occupancy of the 16K window.
	const captured = {model,usage:{context_window:16384,total_tokens:4501,last_shared_tokens:13144,peak_context_tokens:16383,prompt_tokens:21,tokens_per_second:87.25}};
	send('meter',{model,usage:{...captured.usage,total_tokens:16383}});
	await popup.getByText('0%',{exact:true}).waitFor();
	assert.equal(await usedColor(),normalUsedColor);
	assert.equal(await remainingColor(),'rgb(239, 68, 68)','solo generation uses the red warning color on remaining usage');
	send('meter',{model,usage:{...captured.usage,total_tokens:17000}});
	await page.waitForTimeout(2200);
	await popup.getByText('0%',{exact:true}).waitFor();
	assert.equal(await popup.getByText('<1%',{exact:true}).count(),0);
	for (const done of [false,true]) {
		send('meter',{...captured,done,...(done ? {finish_reason:'stop',content:'Concluído'} : {})});
		await popup.getByText('73%',{exact:true}).waitFor();
		assert.equal(await popup.getByText('17.6K',{exact:true}).count(),0);
	}
	console.log('PASS: own context, shared usage, remaining capacity and persistent input/speed in both completion orders.');
} finally { await browser.close(); server.close(); }
