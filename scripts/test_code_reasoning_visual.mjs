import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import { constants } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'vite';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import utils from '../logs/ui-image-26/node_modules/playwright-core/lib/utilsBundle.js';
const {PNG}=utils;

// The route exists only during this test; no inference or chat writes.
const routeDir = new URL('../src/routes/__visual_test/', import.meta.url);
const routeFile = new URL('+page.svelte', routeDir);
await fs.mkdir(routeDir, {recursive:true});
await fs.copyFile(new URL('./fixtures/code-reasoning.svelte',import.meta.url),routeFile,constants.COPYFILE_EXCL);
let server;
let browser;
let cacheDir;
const results = [];
try {
	cacheDir = await fs.mkdtemp(join(tmpdir(), 'neve-vite-code-reasoning-'));
	server = await createServer({cacheDir,server:{host:'127.0.0.1',port:0,strictPort:false,watch:{ignored:['**/*']}}});
	await server.listen();
	browser = await chromium.launch({ignoreDefaultArgs:['--hide-scrollbars']});
	for (const [name,viewport] of [['desktop',{width:1440,height:1000}],['mobile',{width:390,height:844}]]) {
		const page = await browser.newPage({viewport, permissions:['clipboard-read','clipboard-write']});
		await installMobileOfflineApi(page);
		page.setDefaultTimeout(15000);
		const errors = [];
		page.on('pageerror', e => errors.push(e.message));
		await page.goto(server.resolvedUrls.local[0] + '__visual_test', {waitUntil:'domcontentloaded',timeout:90000});
		await page.locator('.code-scroll').first().waitFor({timeout:90000});
		await page.evaluate(() => document.fonts.ready);
		const scrollbar=await page.locator('.code-scroll').first().evaluate(el=>({visibility:getComputedStyle(el,'::-webkit-scrollbar-thumb').visibility,inset:el.closest('.code-body').getBoundingClientRect().right-el.getBoundingClientRect().right}));
		assert.equal(scrollbar.visibility,'visible');
		assert.equal(scrollbar.inset,4);
		assert.equal(await page.locator('.cm-scroller').first().evaluate(el=>getComputedStyle(el,'::-webkit-scrollbar-thumb').visibility),'visible');
		const outerScroll = page.locator('#fixture-scroll');
		for (const block of [page.locator('.code-scroll').first(), page.locator('.cm-scroller').first()]) {
			await block.evaluate(el => el.scrollIntoView({block:'center'}));
			await block.hover();
			await block.evaluate(el => el.scrollTop = el.scrollHeight);
			const before = await outerScroll.evaluate(el => el.scrollTop);
			await page.mouse.wheel(0, 100);
			await page.waitForFunction(top => document.querySelector('#fixture-scroll').scrollTop > top, before);
		}
		const wheelRouting = await outerScroll.evaluate(outer => {
			const blocks = [...outer.querySelectorAll('.code-scroll')];
			const short = blocks.find(el => el.scrollHeight === el.clientHeight && el.scrollWidth === el.clientWidth);
			const wide = blocks.find(el => el.scrollHeight === el.clientHeight && el.scrollWidth > el.clientWidth);
			const tall = blocks[0];
			tall.scrollTop = 0;
			wide.scrollLeft = 0;
			const reachesChat = (el, options) => {
				let reached = false;
				const onWheel = () => { reached = true; };
				outer.addEventListener('wheel', onWheel);
				el.dispatchEvent(new WheelEvent('wheel', {bubbles:true, ...options}));
				outer.removeEventListener('wheel', onWheel);
				return reached;
			};
			const inward = reachesChat(wide, {deltaY:80, shiftKey:true});
			wide.scrollLeft = wide.scrollWidth;
			return {
				short:reachesChat(short, {deltaY:80}), above:reachesChat(tall, {deltaY:-80}),
				inside:reachesChat(tall, {deltaY:80}), across:inward,
				beyond:reachesChat(wide, {deltaY:80, shiftKey:true}), vertical:reachesChat(wide, {deltaY:80})
			};
		});
		assert.deepEqual(wheelRouting, {short:true, above:true, inside:false, across:false, beyond:true, vertical:true});
		const thought = page.locator('#slow-thought .reasoning-text');
		await page.locator('#slow-thought button').click();
		await thought.getByText(/Line 23$/).waitFor();
		await thought.hover();
		await thought.evaluate(el => el.scrollTop = el.scrollHeight);
		const tail = await thought.evaluate(el => el.scrollTop);
		await page.mouse.wheel(0, -12);
		await page.waitForFunction(top => document.querySelector('#slow-thought .reasoning-text').scrollTop < top, tail);
		const reading = await thought.evaluate(el => el.scrollTop);
		for (let i = 1; i <= 3; i++) {
			await page.locator('#append-thought').evaluate(el => el.click());
			await page.waitForFunction(n => document.querySelector('#slow-thought .reasoning-text').textContent.split('Another line').length === n + 1, i);
			await page.waitForTimeout(250);
			assert.equal(await thought.evaluate(el => el.scrollTop), reading, 'Slow chunks moved the reading position');
		}
		await thought.hover();
		await page.mouse.wheel(0, 10000);
		const atTail = () => {
			const el = document.querySelector('#slow-thought .reasoning-text');
			return Math.abs(el.scrollHeight - el.clientHeight - el.scrollTop) <= 1;
		};
		await page.waitForFunction(atTail);
		await page.locator('#append-thought').evaluate(el => el.click());
		await page.waitForFunction(() => document.querySelector('#slow-thought .reasoning-text').textContent.split('Another line').length === 5);
		await page.waitForFunction(atTail);
		const heights = await page.locator('#slow-thought').evaluate(async root => {
			const grid = root.querySelector('[aria-hidden="false"].grid');
			const height = () => grid.getBoundingClientRect().height;
			const samples = [height()];
			document.querySelector('#finish-thought').click();
			const start = performance.now();
			do {
				await new Promise(resolve => requestAnimationFrame(resolve));
				samples.push(height());
			} while (performance.now()-start < 350);
			return samples;
		});
		assert(heights[0]>0 && heights.at(-1)===0 && heights.some(h=>h>0 && h<heights[0]-1), 'Expected animated collapse: '+heights);
		assert(heights.every((h,i)=>!i || h<=heights[i-1]+1), 'Reasoning grew during collapse: '+heights);
		const tool = page.locator('#tool-chevron button');
		assert.equal(await tool.locator('svg').evaluate(el =>
			Math.round(el.getBoundingClientRect().width / parseFloat(getComputedStyle(document.documentElement).fontSize) * 100)), 75);
		await tool.click();
		assert.equal(await tool.getAttribute('aria-expanded'), 'true');
		await tool.click();
		await page.locator('.code-scroll').first().evaluate(el => el.scrollTop = 0);
		for (const mode of ['dark','light']) {
			await page.evaluate(mode => document.documentElement.classList.toggle('dark',mode==='dark'),mode);
			const wide=page.locator('.code-scroll').last();
			await wide.scrollIntoViewIfNeeded();
			const corner=await wide.evaluate(el=>{
				el.scrollTop=el.scrollHeight;el.scrollLeft=el.scrollWidth;
				return {background:getComputedStyle(el,'::-webkit-scrollbar-corner').backgroundColor,vertical:el.scrollHeight>el.clientHeight,horizontal:el.scrollWidth>el.clientWidth,width:el.offsetWidth-el.clientWidth,height:el.offsetHeight-el.clientHeight};
			});
			assert(corner.vertical&&corner.horizontal,'Both scrollbars must exist');
			assert.equal(corner.background,'rgba(0, 0, 0, 0)');
			const shot=PNG.sync.read(await wide.screenshot({path:`logs/code-corner-${name}-${mode}.png`}));
			const pixel=(shot.height-3)*shot.width*4+(shot.width-3)*4;
			if(mode==='dark')assert(Math.max(...shot.data.subarray(pixel,pixel+3))<70,'Scrollbar corner is light');
			await page.locator('.code-scroll').first().scrollIntoViewIfNeeded();
			const metrics = await page.locator('.code-scroll').first().evaluate(el => ({height:el.clientHeight,scrollHeight:el.scrollHeight,width:el.clientWidth,scrollWidth:el.scrollWidth}));
			assert(metrics.scrollHeight > metrics.height);
			assert(metrics.height <= 366);
			await page.locator('.code-scroll').first().hover();
			const outer = await page.locator('#fixture-scroll').evaluate(el => el.scrollTop);
			await page.mouse.wheel(0,180);
			await page.waitForTimeout(200);
			assert(await page.locator('.code-scroll').first().evaluate(el => el.scrollTop > 0));
			assert.equal(await page.locator('#fixture-scroll').evaluate(el => el.scrollTop),outer);
			await page.locator('.code-scroll').first().evaluate(el => el.scrollTop = 0);
			assert.equal(await page.locator('#fixture-reasoning').evaluate(el => getComputedStyle(el).backgroundColor),'rgba(0, 0, 0, 0)');
			assert.equal(await page.locator('#fixture-reasoning .reasoning-header svg').count(),1); // Chevron only.
			assert.equal(await page.locator('[aria-label="Copy reasoning"]').count(),0);
			await page.screenshot({path:`logs/code-reasoning-${name}-${mode}.png`});
			results.push({name,mode,metrics,corner});
		}
		// Target the wrapper's empty strip, not the mobile toast card itself.
		const toastTop = await page.locator('[data-neve-toast] > div').evaluate(el => el.getBoundingClientRect().top);
		await page.locator('#navbar-hit').evaluate((el, top) => el.style.top = `${top - 20}px`, toastTop);
		await page.locator('#navbar-hit').click();
		assert((await page.locator('#navbar-hit').innerText()).endsWith('1'));
		await page.locator('[data-neve-toast]').evaluate(el => el.remove());
		await page.locator('#fixture-reasoning .reasoning-header').click();
		assert.equal(await page.locator('#fixture-reasoning [aria-hidden]').first().getAttribute('aria-hidden'),'true');
		await page.locator('#fixture-reasoning .reasoning-header').click();
		const scroll = page.locator('.code-scroll').first();
		await scroll.evaluate(el => el.scrollTop = 80);
		await page.locator('#append-code').click();
		await page.waitForTimeout(250);
		assert.equal(await scroll.evaluate(el => el.scrollTop),80);
		await page.locator('#stream-reasoning').click();
		await page.locator('#finish').click();
		assert.equal(await page.locator('#fixture-reasoning [aria-hidden]').first().getAttribute('aria-hidden'),'true');
		assert(await page.locator('.cm-scroller').first().evaluate(el => el.clientHeight <= 366 && el.scrollHeight > el.clientHeight));
		await page.locator('.copy-code-button').first().click();
		assert((await page.evaluate(() => navigator.clipboard.readText())).includes('New line'));
		const downloadPromise = page.waitForEvent('download');
		await page.locator('.code-toolbar').first().locator('button').nth(2).click();
		assert.equal((await downloadPromise).suggestedFilename(),'code.python');
		await page.locator('#fixture-preview .code-toolbar button').last().click();
		assert.equal(await page.locator('#preview-count').innerText(),'1');
		await page.route('**/api/v1/utils/code/execute',route => route.fulfill({json:{stdout:'Execution verified',stderr:'',result:null}}));
		await page.locator('#mock-execution').click();
		await page.locator('.run-code-button').first().click();
		await page.getByText('Execution verified',{exact:true}).waitFor();
		await page.locator('#error-toast').click();
		await page.locator('[data-sonner-toast]').waitFor();
		await page.locator('[data-close-button]').click();
		await page.locator('[data-sonner-toast]').waitFor({state:'detached'});
		assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth),false);
		assert(await page.locator('.code-scroll').last().evaluate(el => el.scrollWidth > el.clientWidth));
		await page.locator('#fixture-parsed .reasoning-header').click();
		const parsed = page.locator('#fixture-parsed .reasoning-text [dir="auto"]');
		await parsed.waitFor();
		assert.equal(await parsed.textContent(), 'First paragraph.\n\nSecond paragraph.');
		assert.equal(await parsed.locator('*').count(), 0);
		assert.equal(await page.locator('#fixture-interpreter').evaluate(el => getComputedStyle(el).borderTopWidth),'0px');
		assert.deepEqual(errors,[]);
		await page.close();
	}
	await fs.writeFile('logs/code-reasoning-results.json', JSON.stringify(results,null,2));
	console.log(JSON.stringify(results));
} finally {
	try {
		await browser?.close();
		await server?.close();
		await fs.unlink(routeFile);
		await fs.rmdir(routeDir);
	} finally {
		if (cacheDir) await fs.rm(cacheDir, {recursive:true, force:true, maxRetries:3});
	}
}
