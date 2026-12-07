import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', { single: true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const base = 'http://127.0.0.1:' + server.address().port;
const browser = await chromium.launch();
try {
	const page = await browser.newPage();
	page.setDefaultTimeout(8000);
	await installMobileOfflineApi(page);
	const models = ['Alpha','Beta'].map(name => ({ id:'local/'+name, name, owned_by:'llamacpp', info:{meta:{}} }));
	const [a,b] = models.map(m => m.id);
	let preferred = [a];
	const writes = [];
	await page.route(url => ['/api/models','/api/models/base'].includes(url.pathname), r => r.fulfill({ json:{data:models} }));
	await page.route('**/api/v1/users/user/settings', r => r.fulfill({ json:{ui:{models:preferred}} }));
	await page.route('**/api/v1/users/user/settings/update', r => {
		preferred = r.request().postDataJSON().ui.models;
		writes.push([...preferred]);
		return r.fulfill({ json:{ui:{models:preferred}} });
	});
	await page.route('**/api/v1/chats/?**', r => r.fulfill({ json:['old','second'].map(id=>({id,title:id+' conversation',updated_at:1700000000})) }));
	const chat = { models:[b], title:'Old conversation', history:{currentId:'answer',messages:{
		ask:{id:'ask',role:'user',content:'Hi',parentId:null,childrenIds:['answer']},
		answer:{id:'answer',role:'assistant',model:b,content:'Hi!',done:true,parentId:'ask',childrenIds:[]}
	}}};
	await page.route('**/api/v1/chats/old', async r => {
		await new Promise(resolve=>setTimeout(resolve,250));
		await r.fulfill({ json:{id:'old',chat} });
	});
	await page.route('**/api/tasks/chat/**', r => r.fulfill({ json:{task_ids:[]} }));
	await page.route('**/api/v1/chats/second', async r=>{
		await new Promise(resolve=>setTimeout(resolve,200));
		await r.fulfill({json:{id:'second',chat:{...chat,models:[a]}}});
	});
	const selector = page.locator('#model-selector-0-button');
	const selected = name => selector.getByText(name,{exact:true}).first().waitFor();
	const visit = () => page.locator('a[href="/c/old"]:visible').first().click();
	const newChat = () => page.locator('#sidebar-new-chat-button:visible').first().click();
	await page.goto(base);
	await selected('Alpha');
	await page.locator('[data-suggest-integration="web_search"]').click();
	const chip = page.locator('.message-input-active-controls button').filter({hasText:/Busca|Search/i});
	await chip.waitFor();
	await page.locator('#chat-input').fill('Rascunho de teste');
	await page.evaluate(()=>{
		window.badSelectorFrames=[];
		const sample=()=>{
			const el=document.getElementById('model-selector-0-button');
			if(!el?.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) || !/Alpha|Beta/.test(el?.innerText??''))
				window.badSelectorFrames.push(el?.innerText??'absent');
			window.frameId=requestAnimationFrame(sample);
		};
		sample();
	});
	await visit();
	await selected('Beta');
	await page.locator('#chat-input:visible').waitFor();
	assert.equal(await chip.count(),0,'Draft integration leaked into another chat');
	await page.locator('a[href="/c/second"]:visible').first().click();
	await selected('Alpha');
	await visit();
	await selected('Beta');
	await newChat();
	await selected('Alpha');
	await chip.waitFor();
	assert.equal(await page.locator('#chat-input').innerText(),'Rascunho de teste');
	assert.deepEqual(await page.evaluate(()=>{cancelAnimationFrame(window.frameId);return window.badSelectorFrames}),[]);
	await chip.click();
	await page.locator('#chat-input').fill('');
	await visit();
	await selected('Beta');
	await newChat();
	await selected('Alpha');
	await page.locator('[data-suggest-integration="web_search"]').waitFor();
	assert.equal(await chip.count(),0,'Deselected integration returned');
	await page.goto(base+'/c/old');
	await selected('Beta');
	await page.reload();
	await selected('Beta');
	assert(!writes.some(ids => ids.includes(b)), 'reading a chat must not change the account preference');
	await page.locator('#chat-input').fill('Test the selected chat model');
	const saved = page.waitForRequest(r => r.url().endsWith('/users/user/settings/update') && r.postDataJSON()?.ui.models?.includes(b));
	await page.locator('#send-message-button').click();
	await saved;
	await newChat();
	await selected('Beta');
	assert.deepEqual(preferred,[b]);
	console.log('PASS: old chat keeps Beta; new chat keeps Alpha after browsing, then switches to Beta after sending.');
} finally { await browser.close(); server.close(); }
