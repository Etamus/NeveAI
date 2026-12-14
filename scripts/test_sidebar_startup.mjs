import assert from 'node:assert/strict';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';
const {chromium} = await import('playwright').catch(e => {
	if (e.code !== 'ERR_MODULE_NOT_FOUND') throw e;
	return import('../logs/ui-image-26/node_modules/playwright/index.mjs');
});
const base = process.env.NEVE_TEST_BASE ?? 'http://127.0.0.1:8080';
const browser = await chromium.launch({chromiumSandbox:true});
try {
	for (const [width, stored, margin] of [[1440, 'true', 342], [1440, 'false', 0], [390, 'true', 0]]) {
		const page = await browser.newPage({viewport:{width,height:850}, serviceWorkers:'block'});
		await page.context().route('**/*', r=>r.request().method()==='GET' && new URL(r.request().url()).origin===base ? r.continue() : r.abort());
		await page.routeWebSocket('**/*', ws=>ws.close());
		await installMobileOfflineApi(page);
		await page.addInitScript(open=>{
			localStorage.sidebar=open;
			localStorage.sidebarWidth='342';
			window.paneFrames=[];
			const read=()=>{
				const pane=document.querySelector('[data-sidebar-pane]');
				if (pane) window.paneFrames.push({x:pane.getBoundingClientRect().left, margin:parseFloat(getComputedStyle(pane).marginLeft),
					state:document.querySelector('#sidebar[data-state]')?.dataset.state});
				if(window.paneFrames.length<40) requestAnimationFrame(read);
			};
			requestAnimationFrame(read);
		}, stored);
		await page.goto(base+'/?neve-desktop=1');
		await page.waitForFunction(()=>window.paneFrames.length===40);
		const frames = await page.evaluate(()=>window.paneFrames);
		assert(frames.every(f=>Math.abs(f.x-frames[0].x)<0.5 && f.margin===margin), `Startup pane moved (width ${width}, saved ${stored}): ${JSON.stringify(frames.slice(0,6))}`);
		assert(frames.every(f=>f.state===String(margin>0)));
		console.log(`PASS ${width}px, saved ${stored}: stable at ${margin}px from the first frame`);
		await page.close();
	}
} finally { await browser.close(); }
