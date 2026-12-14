import assert from 'node:assert/strict';
import { mkdir, readFile } from 'node:fs/promises';
import { resolve, sep } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const {chromium} = await import('playwright').catch(e => {
	if (e.code !== 'ERR_MODULE_NOT_FOUND') throw e;
	return import('../logs/ui-image-26/node_modules/playwright/index.mjs');
});
const base = process.env.NEVE_TEST_BASE ?? 'http://127.0.0.1:8080';
const output = resolve(process.argv[2] ?? 'logs/capturas-agente');
await mkdir(output,{recursive:true});
let saved, files;
const db = new DatabaseSync('backend/data/neve.db',{readOnly:true});
try {
	saved = db.prepare('SELECT id,title,chat FROM chat ORDER BY updated_at DESC LIMIT 50').all().map(row => ({...row,chat:JSON.parse(row.chat)}));
	const current = c => c.chat.history?.messages[c.chat.history.currentId];
	const shots = c => current(c)?.statusHistory?.filter(s=>s.screenshot) ?? [];
	const approved = saved.find(c => shots(c).length && current(c).statusHistory.some(s=>s.description?.startsWith('N\u00e3o houve erros')));
	const latest = saved.find(c=>shots(c).length && c !== approved);
	saved = [approved, latest].filter(Boolean);
	assert.equal(saved.length,2,'Need two recent real chats with a capture in the last response');
	const find = db.prepare('SELECT path FROM file WHERE id=?');
	files = new Map(saved.flatMap(c => Object.values(c.chat.history.messages)).flatMap(m => m.statusHistory ?? [])
		.filter(s=>s.screenshot?.file_id).map(s=>[s.screenshot.file_id,find.get(s.screenshot.file_id)?.path]));
} finally { db.close(); }

const browser = await chromium.launch({executablePath:process.env.TEST_BROWSER,chromiumSandbox:true});
const reports = [];
try {
	const viewports = [[1440,850,1],[1280,720,1.25],[1366,768,1.5],[1536,864,1.75],[390,820,1]];
	for (const [index, chat] of saved.entries()) for (const [width,height,scale] of viewports) {
		const page = await browser.newPage({locale:'pt-BR',viewport:{width,height},deviceScaleFactor:scale,serviceWorkers:'block'});
		await page.context().route('**/*',r=>r.request().method()==='GET' && new URL(r.request().url()).origin===base ? r.continue() : r.abort());
		await page.routeWebSocket('**/*',ws=>ws.close());
		await installMobileOfflineApi(page);
		await page.addInitScript(()=>localStorage.setItem('neveai.language','pt-BR'));
		await page.route(base+'/api/v1/chats/'+chat.id,r=>r.fulfill({json:chat}));
		await page.route('**/api/tasks/chat/**',r=>r.fulfill({json:{task_ids:[]}}));
		const uploads = resolve('backend/data/uploads') + sep;
		for (const [id,path] of files) if (path?.toLowerCase().endsWith('.webp') && resolve(path).startsWith(uploads)) await page.route('**/api/v1/files/'+id+'/content',async r=>
			r.fulfill({contentType:'image/webp',body:await readFile(path)}));
		await page.goto(base+'/c/'+chat.id);
		const message = page.locator('#message-'+chat.chat.history.currentId);
		const stages = message.locator('[data-project-agent-steps]').last();
		const capture = stages.locator('[data-coding-check-screenshot]').last();
		await capture.scrollIntoViewIfNeeded();
		await capture.locator('img').waitFor();
		assert(await capture.evaluate(el=>{
			const image=el.querySelector('img').getBoundingClientRect(), card=el.getBoundingClientRect();
			return Math.abs(image.top-card.top-el.clientTop)<0.1 && Math.abs(image.height-el.clientHeight)<0.1;
		}), 'Saved screenshot fills the thumbnail to the inside of its top border');
		await capture.click();
		const viewport = page.locator('#messages-container');
		const box = await viewport.boundingBox();
		await page.mouse.move(box.x+box.width*.65, box.y+box.height*.65);
		// Exercise the bottom-wheel lock, unlike a programmatic jump to the end.
		await page.mouse.wheel(0,12000);
		await page.mouse.wheel(0,12000);
		await page.waitForTimeout(130);
		await page.screenshot({path:resolve(output,`${index+1}-${width}-expandida.png`)});
		const textArea = await stages.evaluate(group=>{
			const lines = [...group.querySelectorAll(':scope > div > span')].slice(-2).map(el=>el.getBoundingClientRect());
			const x = Math.floor(Math.min(...lines.map(r=>r.left)));
			const y = Math.floor(lines[0].top);
			return {x,y,width:Math.min(innerWidth,Math.ceil(Math.max(...lines.map(r=>r.right))))-x,
				height:Math.ceil(lines.at(-1).bottom)-y};
		});
		const textExpanded = await page.screenshot({clip:textArea});
		await page.evaluate(() => {
			const viewport = document.querySelector('#messages-container');
			const group = [...viewport.querySelectorAll('[data-project-agent-steps]')].at(-1);
			const rows = [...group.querySelectorAll(':scope > div > span')].slice(-2);
			const layout = () => ({gap:viewport.scrollHeight-viewport.clientHeight-viewport.scrollTop,
				y:rows.map(el=>el.getBoundingClientRect().top), scroll:viewport.scrollTop, height:viewport.scrollHeight,
				composer:document.querySelector('#chat-input').getBoundingClientRect().top});
			window.captureFrames = [];
			document.addEventListener('click',event=>{
				if (!event.target.closest('[data-coding-check-screenshot]')) return;
				window.captureFrames.push(layout());
				const frame = () => { window.captureFrames.push(layout()); if(window.captureFrames.length<23) requestAnimationFrame(frame); };
				requestAnimationFrame(frame);
			},{capture:true, once:true});
		});
		const point = await capture.evaluate(el=>{
			const {left,right,top,bottom}=el.getBoundingClientRect();
			for(let y=Math.min(innerHeight-1,bottom-3);y>=Math.max(0,top);y-=3)
				if(el.contains(document.elementFromPoint((left+right)/2,y)))return {x:(left+right)/2,y};
		});
		assert(point, 'Capture must be clickable from the end of the chat without scrolling it into view');
		await page.mouse.click(point.x,point.y);
		await page.waitForFunction(()=>window.captureFrames.length===23);
		const frames = await page.evaluate(()=>window.captureFrames);
		const initial = frames[0];
		assert(initial.gap <= 1, 'Replayed click must occur at the end of the chat');
		const largestShift = Math.max(...frames.flatMap(f=>f.y.map((y,i)=>Math.abs(y-initial.y[i]))));
		const sameTextPixels = textExpanded.equals(await page.screenshot({clip:textArea}));
		reports.push({chat:index+1,width,scale,largestShift,sameTextPixels,frames:[frames[0],frames[1],frames.at(-1)]});
		assert.equal(await capture.getAttribute('aria-expanded'),'false');
		await page.screenshot({path:resolve(output,`${index+1}-${width}-recolhida.png`)});
		await page.close();
	}
} finally { await browser.close(); }
console.log(JSON.stringify(reports,null,2));
if (!process.env.NEVE_CAPTURE_BASELINE) assert(reports.every(r=>r.largestShift<=1/32), 'Visible review lines shifted during a painted frame');
if (!process.env.NEVE_CAPTURE_BASELINE) assert(reports.every(r=>r.sameTextPixels), 'Rendered result lines changed pixels');
