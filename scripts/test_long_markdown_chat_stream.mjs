import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv(process.env.TEST_BUILD ?? 'build', { single: true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
let browser;
try {
	browser = await chromium.launch();
	const page = await browser.newPage();
	await installMobileOfflineApi(page);
	const model = 'local/mobile-fixture', chat = 'long-stream', reply = 'long-answer';
	await page.route('**/api/config', r => r.fulfill({json: { name:'Neve AI', default_models:model,
		features:{auth:false,enable_websocket:true} }}));
	let socket;
	await page.routeWebSocket('**/ws/socket.io/**', ws => {
		ws.send('0' + JSON.stringify({sid:'test', upgrades:[], pingInterval:60000, pingTimeout:20000, maxPayload:1000000}));
		ws.onMessage(data => { if (String(data).startsWith('40')) { socket=ws; ws.send('40{"sid":"fixture"}'); } });
	});
	const source = Array.from({length:512}, (_,i) =>
		(`Paragraph ${i} starts with **some bold text** and a longer explanation.`).padEnd(126, 'x')
	).join('\n\n') + '\n\n[Guide][manual]';
	await page.route('**/api/v1/chats/' + chat, r => r.fulfill({json:{id:chat,chat:{models:[model],history:{currentId:reply,messages:{
		user:{id:'user',childrenIds:[reply],parentId:null,role:'user',content:'Example'},
		[reply]:{id:reply,parentId:'user',childrenIds:[],role:'assistant',model,done:false,content:source}
	}}}}}));
	await page.route('**/api/tasks/chat/' + chat, r => r.fulfill({json:{task_ids:['active']}}));
	await page.goto('http://127.0.0.1:' + server.address().port + '/c/' + chat);
	const row = page.locator('#message-' + reply + ':visible').first();
	await row.getByText('some bold text',{exact:true}).last().waitFor();
	const send = data => socket.send('42' + JSON.stringify(['events',{chat_id:chat,message_id:reply,data:{type:'chat:completion',data}}]));
	await page.exposeFunction('deliverTestDelta', marker => send({choices:[{delta:{content:marker}}]}));
	let tail = '';
	const paintMs = [];
	for (let i = 0; i < 32; i++) {
		const marker = ' Tail' + i.toString().padStart(2,'0') + '!';
		tail += marker;
		paintMs.push(await row.evaluate(async (root, marker) => {
			await new Promise(r => setTimeout(r, 100));
			return new Promise((resolve, reject) => {
				const start = performance.now();
				const timeout = setTimeout(() => { observer.disconnect(); reject(new Error('Missing live delta: ' + marker)); }, 8000);
				const observer = new MutationObserver(() => {
					if (!root.textContent.includes(marker)) return;
					observer.disconnect(); clearTimeout(timeout);
					requestAnimationFrame(() => resolve(performance.now()-start));
				});
				observer.observe(root, {childList:true, characterData:true, subtree:true});
				window.deliverTestDelta(marker);
			});
		}, marker));
	}
	const changed = source.replace('Paragraph 2 starts', 'Amended paragraph starts') + tail + '\n\n[manual]: https://example.org/manual-path';
	send({content:changed,done:true});
	await row.getByRole('link',{name:'Guide',exact:true}).waitFor();
	assert.equal(await row.getByRole('link',{name:'Guide',exact:true}).getAttribute('href'), 'https://example.org/manual-path');
	assert.ok((await row.textContent()).includes('Amended paragraph starts'));
	assert.equal(await row.locator('strong').count(),512);
	const sorted = paintMs.slice(2).sort((a,b)=>a-b);
	console.log('PASS: 64 KiB, 512 paragraphs, 32 live deltas, corrected earlier text and a forward reference.', {
		medianUpdateMs:Math.round(sorted[Math.floor(sorted.length*.5)]), p95UpdateMs:Math.round(sorted[Math.floor(sorted.length*.95)])
	});
} finally {
	await browser?.close();
	await new Promise(resolve => server.close(resolve));
}
