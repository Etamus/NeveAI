// Read-only smoke test for the original and recent Western artifacts. All network is mocked.
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { mkdir, readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
const {chromium} = await import('playwright').catch(e => {
	if (e.code !== 'ERR_MODULE_NOT_FOUND') throw e;
	return import('../logs/ui-image-26/node_modules/playwright/index.mjs');
});

const output = resolve('logs/western-comparison');
await mkdir(output,{recursive:true});
const db = new DatabaseSync('backend/data/neve.db',{readOnly:true});
let cases;
try {
	cases = db.prepare(`SELECT id,title,chat FROM chat WHERE title LIKE '%Red Dead Redemption 2%' ORDER BY updated_at DESC LIMIT 12`).all()
		.map(row=>{
			const c=JSON.parse(row.chat);
			const m=c.history?.messages[c.history.currentId];
			const html = [...(m?.content ?? '').matchAll(/^```html[^\n]*\n([\s\S]*?)^```\s*$/gmi)].map(x=>x[1]).filter(s=>s.includes('<html')).at(-1);
			return {id:row.id,model:m?.model,html};
		}).filter(row=>row.html).slice(0,4);
	assert(cases.length>=2);
} finally { db.close(); }
const vendor = await readFile('backend/project_agent/vendors/three-r128/three.min.js');
const browser = await chromium.launch({chromiumSandbox:true, args:['--enable-unsafe-swiftshader']});
try {
	for (const [i,row] of cases.entries()) {
		const page = await browser.newPage({viewport:{width:1280,height:720}, serviceWorkers:'block'});
		const starts=/^(?:come[çc]ar|cavalgar|iniciar|jogar|start|entrar|clique para jogar)(?!.*(?:vida|novamente))/i;
		const errors=[];
		page.on('pageerror', e=>errors.push(e.message));
		page.on('console', msg=>{if(msg.type()==='error' && !msg.text().includes('net::ERR_BLOCKED_BY_CLIENT')) errors.push(msg.text());});
		await page.route('**/*',route=>{
			const url=route.request().url();
			if(url==='http://127.0.0.1:4179/game')return route.fulfill({contentType:'text/html',body:row.html});
			if(url==='https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js')return route.fulfill({contentType:'text/javascript',body:vendor});
			return route.abort('blockedbyclient');
		});
		await page.goto('http://127.0.0.1:4179/game');
		await page.waitForTimeout(1000);
		const start = page.getByText(starts).filter({visible:true}).last();
		const startLabel = await start.count() ? await start.innerText() : null;
		if (startLabel) await start.click({timeout:3500}).catch(e=>errors.push(e.message.split('\n')[0]));
		await page.waitForTimeout(750);
		await page.keyboard.down('w');
		await page.waitForTimeout(750);
		await page.keyboard.up('w');
		const visible = await page.evaluate(()=>({
			canvas:[...document.querySelectorAll('canvas')].map(c=>[c.width,c.height]),
			text:document.body.innerText.trim().replace(/\s+/g,' ').slice(0,360),
			pointerLock:!!document.pointerLockElement,
		}));
		await page.screenshot({path:resolve(output,`${i+1}.png`)});
		console.log(JSON.stringify({id:row.id,model:row.model,startLabel,...visible,errors:[...new Set(errors)].slice(0,8)}));
		await page.close();
	}
} finally { await browser.close(); }
