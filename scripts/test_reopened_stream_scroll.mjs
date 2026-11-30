import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', {single: true}));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch({executablePath: process.env.TEST_BROWSER});
try {
	for (const taskVisible of [true, false]) {
		const page = await browser.newPage({viewport: {width: 1440, height: 800}});
		await installMobileOfflineApi(page);
		let ws;
		await page.routeWebSocket('**/ws/socket.io/**', socket => {
			ws = socket;
			socket.send('0' + JSON.stringify({sid:'engine',upgrades:[],pingInterval:60000,pingTimeout:20000,maxPayload:1000000}));
			socket.onMessage(data => { if (String(data).startsWith('40')) socket.send('40{"sid":"session"}'); });
		});
		const model = 'local/mobile-fixture';
		await page.route('**/api/config', r => r.fulfill({json:{name:'Neve AI',version:'3.5.45',
			default_models:model, features:{auth:false,enable_websocket:true}}}));
		const chats = ['reading', 'other'].map(id => ({id,title:id,updated_at:1700000000}));
		let content = 'Existing text.\n\n'.repeat(80);
		for (const {id} of chats) {
			await page.route('**/api/v1/chats/' + id, r => r.fulfill({json:{id, chat:{title:id,models:[model],
				history:{currentId:'a-'+id,messages:{
					u:{id:'u',role:'user',content:'Hello',parentId:null,childrenIds:['a-'+id]},
					['a-'+id]:{id:'a-'+id,role:'assistant',model,parentId:'u',childrenIds:[],content:id==='reading'?content:'Done',done:id!=='reading'||!taskVisible}
				}}}}}));
		}
		await page.route('**/api/v1/chats/?**', r => r.fulfill({json:chats}));
		await page.route('**/api/tasks/chat/**', r => r.fulfill({json:{task_ids:taskVisible && r.request().url().endsWith('/reading')?['running']:[]}}));
		const pane = page.locator('#messages-container');
		const geometry = () => pane.evaluate(e => ({top:e.scrollTop, max:e.scrollHeight-e.clientHeight}));
		await page.goto('http://127.0.0.1:'+server.address().port+'/c/reading');
		await pane.waitFor();
		await page.locator('a[href="/c/other"]:visible').first().click();
		await page.locator('#message-a-other').waitFor();
		if(taskVisible) await page.evaluate(()=>{
			const observer=new MutationObserver(()=>{
				const row=document.getElementById('message-a-reading');
				if(row) { row.dataset.chatLayoutPending='true'; observer.disconnect(); }
			});
			observer.observe(document.body,{childList:true,subtree:true});
		});
		const openedAt=performance.now();
		await page.locator('a[href="/c/reading"]:visible').first().click();
		await page.locator('#message-a-reading').waitFor();
		await page.waitForFunction(()=>document.getElementById('messages-container')?.checkVisibility({visibilityProperty:true}));
		if(taskVisible) {
			assert.equal(await page.locator('#message-a-reading').getAttribute('data-chat-layout-pending'),'true');
			console.log('Visible with a still-pending renderer:',Math.round(performance.now()-openedAt),'ms after sidebar click');
			await page.locator('#message-a-reading').evaluate(row=>delete row.dataset.chatLayoutPending);
		}
		const start = await geometry();
		assert(start.max > 100 && Math.abs(start.max-start.top) <= 1, 'opens at the latest content: '+JSON.stringify(start));
		async function burst(label, done = false) {
			const before = await geometry();
			for (let i=0; i<6; i++) {
				content += ('\n\nMore streamed lines.').repeat(4) + ' ' + label + i;
				ws.send('42'+JSON.stringify(['events',{chat_id:'reading',message_id:'a-reading',
					data:{type:'chat:completion',data:{content,done:done && i===5}}}]));
				await page.waitForTimeout(35);
			}
			await page.waitForFunction(text=>document.getElementById('message-a-reading')?.textContent.includes(text), label+'5');
			await page.waitForTimeout(180);
			const after = await geometry();
			assert(after.max > before.max + 50);
			assert(Math.abs(after.top-before.top)<=1, label+': moved '+(after.top-before.top)+'px (task visible: '+taskVisible+')');
		}
		await burst('untouched');
		await pane.evaluate(e=>{e.scrollTop -= 180;});
		await burst('reading-above');
		await page.locator('[data-scroll-to-bottom]').click();
		await page.waitForFunction(() => {
			const e = document.querySelector('#messages-container');
			return e.scrollHeight - e.clientHeight - e.scrollTop <= 1;
		});
		await page.waitForTimeout(100);
		await burst('after-explicit-jump');
		await pane.evaluate(e=>{e.scrollTop=e.scrollHeight;});
		await pane.hover();
		await page.mouse.wheel(0,100);
		await page.waitForTimeout(200);
		await burst('wheel-at-end', true);
		await page.close();
		console.log('PASS sidebar return, streamed growth, manual scroll and completion; task visible:',taskVisible);
	}
} finally { await browser.close(); server.close(); }
