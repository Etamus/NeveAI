import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { preview } from 'vite';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = await preview({configFile:false,build:{outDir:'build'},preview:{host:'127.0.0.1',port:0}});
let browser;
try {
	const base = `http://127.0.0.1:${server.httpServer.address().port}`;
	browser = await chromium.launch({...process.env.TEST_BROWSER ? {executablePath:process.env.TEST_BROWSER} : {channel:'msedge'},args:['--mute-audio']});
	const model = 'local/mobile-fixture';
	const history = {currentId:'r3', messages:{}};
	const board = 'Board with an unusually long filename that must not stretch either dropdown beyond what fits in the artifact pane';
	for (const [i, name] of [board, 'Reports', 'Metrics'].entries()) {
		const n = i + 1;
		const audio = name==='Metrics' ? '<button id="sound">Start sound</button><script>document.querySelector("#sound").onclick=async()=>{'+
			'const ctx=new AudioContext();window.testAudio=ctx;const osc=ctx.createOscillator();osc.connect(ctx.destination);'+
			'const stream=ctx.createMediaStreamDestination();osc.connect(stream);const media=new Audio();'+
			'media.srcObject=stream.stream;window.testMedia=media;osc.start();await Promise.all([ctx.resume(),media.play()]);};</script>' : '';
		history.messages['u'+n] = {id:'u'+n,role:'user',content:name,parentId:i ? 'r'+i : null,childrenIds:['r'+n],timestamp:1700000000+i*2};
		history.messages['r'+n] = {id:'r'+n,role:'assistant',model,done:true,parentId:'u'+n,childrenIds:n===3?[]:['u'+(n+1)],timestamp:1700000001+i*2,
			content:'```html\n<html><head><title>'+name+'</title><style>body{padding:24px;font:16px system-ui}header{border-bottom:1px solid #789abc}</style></head><body><header><h1>'+name+'</h1></header><label>Search <input id="name"></label>'+audio+'</body></html>\n```'};
	}
	history.messages.r3.files = [{generated:true,source:'artifact-edit',id:'saved-view',name:'Summary.html',type:'file',content_type:'text/html'}];

	for (const viewport of [{width:1680,height:900},{width:390,height:844}]) {
		const mobile = viewport.width < 1024;
		const context = await browser.newContext({viewport, locale:'pt-BR', colorScheme:mobile ? 'light' : 'dark', hasTouch:mobile, isMobile:mobile, acceptDownloads:true});
		await context.addInitScript(() => {
			window.nativeMuted = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, 'muted').get;
		});
		const page = await context.newPage();
		page.setDefaultTimeout(10000);
		await installMobileOfflineApi(page);
		const errors = [];
		let reads = 0;
		page.on('pageerror', error => errors.push(error.message));
		await page.route('**/api/v1/chats/artifact-tabs',r=>r.fulfill({json:{id:'artifact-tabs', title:'Artifact tabs', user_id:'mobile-fixture-user', chat:{history,models:[model],title:'Artifact tabs'}}}));
		await page.route('**/api/v1/files/saved-view/content',r=>{reads++;return r.fulfill({body:'<h1>Saved source</h1>',contentType:'text/html; charset=utf-8'});});
		await page.goto(base+'/c/artifact-tabs');
		const panel = page.locator('#artifacts-container');
		const card = page.locator('[data-artifact-open]').filter({hasText:'Metrics'});
		await card.click();
		const active = panel.getByRole('tab', {selected:true});
		const plus = panel.locator('[data-artifact-menu]');
		const overflow = panel.locator('[data-artifact-overflow]');
		const activeFrame = '[data-active-artifact-preview] iframe';
		const frame = panel.frameLocator(activeFrame);
		const menu = page.getByRole('menu');
		const controlTips = page.getByRole('tooltip', { name: /^(Mais abas|Nova aba)$/ });
		async function checkControlTooltip(control, name) {
			assert.equal(await control.getAttribute('title'), null);
			await control.focus();
			await page.waitForTimeout(400);
			assert.equal(await controlTips.count(), 0, 'Returning focus to a menu button must not summon its tooltip');
			await control.hover();
			await page.waitForTimeout(150);
			assert.equal(await controlTips.count(), 0, 'The tooltip waits before opening');
			await page.getByRole('tooltip', {name, exact:true}).waitFor();
		}
		const tabNames = () => panel.getByRole('tab').allTextContents();
		const codeOption = menu.locator('[data-artifact-menu-kind="code"]');
		async function checkMenuBounds() {
			const [menuBox, panelBox] = await Promise.all([menu.boundingBox(), panel.boundingBox()]);
			assert(menuBox.x >= panelBox.x && menuBox.x + menuBox.width <= panelBox.x + panelBox.width + 1,
				`Menu must fit in the panel: ${JSON.stringify({menuBox,panelBox})}`);
			assert(menuBox.width <= 217, 'Long labels must not resize the menu');
		}
		async function checkSpacing() {
			const boxes = await panel.locator('[data-artifact-tab-key], [data-artifact-menu], [data-artifact-overflow]').evaluateAll(elements =>
				elements.map(element => ({left:element.getBoundingClientRect().left,right:element.getBoundingClientRect().right,tab:element.hasAttribute('data-artifact-tab-key')})));
			assert(boxes.every((box,i) => i === 0 || box.left >= boxes[i-1].right + (!box.tab && boxes[i-1].tab ? 9.95 : 3.95)),
				`Tab controls too close: ${JSON.stringify(boxes)}`);
		}
		const selected = async (label) => active.filter({hasText:label}).waitFor({timeout:10000});
		const heading = async (name) => frame.getByRole('heading',{name,exact:true}).waitFor({timeout:20000});
		const add = async (name) => {
			await plus.click();
			const option = menu.getByRole('menuitem',{name});
			await option.waitFor();
			await checkMenuBounds();
			await option.click();
			await menu.waitFor({state:'hidden'});
		};
		const switchTo = async (name) => {
			const direct = panel.getByRole('tab',{name});
			if (await direct.count()) await direct.click();
			else {await overflow.click(); await menu.getByRole('menuitem',{name:name.source.split(': ').at(-1),exact:true}).click();}
		};
		await heading('Metrics');
		await checkSpacing();
		assert.equal((await plus.boundingBox()).width,32);
		assert.equal((await plus.boundingBox()).height,32);
		assert.equal(await active.locator('..').evaluate(el=>getComputedStyle(el).borderRightWidth),'0px');
		const cardWrapper = card.locator('..');
		assert.equal(await cardWrapper.getAttribute('data-artifact-selected'),'true');
		if (!mobile) {
			await page.mouse.move(10,10);
			assert.equal(await cardWrapper.locator('.save').evaluate(el=>getComputedStyle(el).opacity),'1');
			const label = active.locator('span.truncate');
			assert.equal(await active.getAttribute('title'),null, 'No immediate native tooltip');
			await label.hover();
			await page.waitForTimeout(300);
			assert.equal(await page.getByRole('tooltip').filter({hasText:'Metrics'}).count(),0);
			await page.getByRole('tooltip').filter({hasText:'Metrics'}).waitFor();
			await page.mouse.move(10,10);
		}
		assert.equal(await plus.getAttribute('aria-label'),'Nova aba');
		if (!mobile) await checkControlTooltip(plus, 'Nova aba');
		const input = frame.locator('#name');
		await input.fill('temporary preview state');
		await frame.locator('#sound').click();
		const audioFrame = await (await panel.locator(activeFrame).elementHandle()).contentFrame();
		await audioFrame.waitForFunction(()=>window.testAudio?.state==='running' && window.testAudio.currentTime>0);
		await audioFrame.waitForFunction(()=>!window.testMedia?.paused && !window.nativeMuted.call(window.testMedia));
		await plus.click();
		await codeOption.waitFor();
		assert.equal(await codeOption.innerText(),'index.html');
		assert.equal(await menu.getByRole('menuitem',{name:/^(Código|Visualização)[: ·]/}).count(),0);
		await checkMenuBounds();
		assert(await menu.getByText(board,{exact:true}).evaluate(el => el.scrollWidth > el.clientWidth));
		assert.equal(await menu.getByRole('separator').count(),1);
		assert.equal(await menu.getByRole('menuitem',{name:/Board|Reports|Summary/}).count(),3);
		assert.equal(await menu.getByRole('menuitem',{name:/Atualizar/}).count(),0);
		assert.equal(reads, 0, 'Opening the menu does not read saved artifact files');
		await page.screenshot({path:`logs/artifact-tabs-menu-${viewport.width}.png`,animations:'disabled'});
		const previewBounds = await panel.locator(activeFrame).boundingBox();
		await panel.getByRole('button',{name:'Fechar menu'}).waitFor();
		await page.mouse.click(previewBounds.x+previewBounds.width/2,previewBounds.y+previewBounds.height/2);
		await menu.waitFor({state:'hidden'});
		await add(/^index\.html$/);
		if (!mobile) {
			await page.waitForTimeout(400);
			assert.equal(await controlTips.count(),0,'Adding a tab must not leave a control tooltip');
		}
		const editor = panel.locator('.cm-content');
		await editor.waitFor();
		assert.equal(await panel.locator('iframe:visible').count(),0);
		assert(!audioFrame.isDetached(),'Opening the code must not reload the preview');
		await audioFrame.waitForFunction(()=>window.testAudio?.state==='suspended');
		await audioFrame.waitForFunction(()=>window.nativeMuted.call(window.testMedia));
		assert.match(await active.getAttribute('aria-label'),/^Código: /);
		await switchTo(/Visualização: Metrics/);
		await heading('Metrics');
		assert.equal(await input.inputValue(),'temporary preview state');
		await audioFrame.waitForFunction(()=>window.testAudio?.state==='running');
		await audioFrame.waitForFunction(()=>!window.nativeMuted.call(window.testMedia));
		const editorText = history.messages.r3.content.split('\n').slice(1,-1).join('\n').replace('<h1>Metrics</h1>','<h1>Edited Metrics</h1>');
		if (await panel.getByRole('tab',{name:/^Código:/}).count()) await panel.getByRole('tab',{name:/^Código:/}).click();
		else {
			await overflow.click();
			await codeOption.click();
		}
		await editor.fill(editorText);
		if (!mobile) await card.click();
		else await switchTo(/Visualização: Metrics/);
		await heading('Edited Metrics');
		assert.match(await active.getAttribute('aria-label'),/^Visualização: Metrics$/);
		await frame.locator('#sound').click();
		const previousPreview = await (await panel.locator(activeFrame).elementHandle()).contentFrame();
		await previousPreview.waitForFunction(()=>window.testAudio?.state==='running');
		await add(/Reports/);
		await heading('Reports');
		assert(!previousPreview.isDetached(),'Switching previews preserves the inactive page');
		await previousPreview.waitForFunction(()=>window.testAudio?.state==='suspended');
		if (!mobile) {
			const before = await tabNames();
			const from = await panel.getByRole('tab',{name:'Visualização: Metrics'}).boundingBox();
			const to = await active.boundingBox();
			await page.mouse.move(from.x+20,from.y+from.height/2);
			await page.mouse.down();
			await page.mouse.move(to.x+to.width-6,to.y+to.height/2,{steps:12});
			const dragging = panel.locator('[data-drag-origin]');
			assert((await dragging.boundingBox()).x > from.x + 50, 'The tab itself must follow the pointer');
			await page.waitForFunction(left => document.querySelector('[role="tab"][aria-selected="true"]').closest('[data-artifact-tab-key]').getBoundingClientRect().left < left - 30, to.x);
			assert.equal(await panel.locator('[data-drop-side]').count(),0);
			await page.screenshot({path:'logs/artifact-tabs-drag-1680.png',animations:'disabled'});
			await page.mouse.up();
			assert.deepEqual(await tabNames(),[...before.slice(1),before[0]],'Dragging a tab does not activate it');
			await heading('Reports');
			await page.waitForFunction(() => ![...document.querySelectorAll('[data-artifact-tab-key]')].some(el => el.getAnimations().length));
			const moved = await panel.getByRole('tab',{name:'Visualização: Metrics'}).boundingBox();
			const left = await panel.getByRole('tab').first().boundingBox();
			await page.mouse.move(moved.x+20,moved.y+moved.height/2);
			await page.mouse.down();
			await page.mouse.move(left.x+4,left.y+left.height/2,{steps:12});
			await page.mouse.up();
			assert.deepEqual(await tabNames(),before,'Can drag in both directions');
		}
		await add(/Board with/);
		await heading(board);
		assert(await active.locator('span.truncate').evaluate(label => {
			const tab = label.closest('[data-artifact-tab-key]');
			const close = tab.querySelector('.tab-close').getBoundingClientRect();
			return close.width === 25 && close.height === 25 &&
				tab.getBoundingClientRect().right - close.right >= 7.95 &&
				label.scrollWidth > label.clientWidth && close.left - label.getBoundingClientRect().right >= 4.95;
		}), 'Keep the larger close button clear of the truncated text and the edge');
		if (!mobile) await active.hover();
		await panel.locator('[role="tablist"]').screenshot({path:`logs/artifact-tab-label-spacing-${viewport.width}.png`,animations:'disabled'});
		await add(/Summary.html/);
		await heading('Saved source');
		assert.equal(reads,1);
		await selected(/Summary/);
		await add(/^Summary\.html$/);
		await editor.waitFor();
		assert.equal(await plus.count(),0,'Do not show an empty new-tab menu');
		await switchTo(/Visualização: Summary.html/);
		await heading('Saved source');
		assert.equal(await plus.count(),0);
		if (!mobile) {
			const gutter = await page.locator('[data-pane-resizer-id="controls-resizer"]').boundingBox();
			await page.mouse.move(gutter.x+gutter.width/2, gutter.y+gutter.height/2);
			await page.mouse.down();
			await page.mouse.move(viewport.width-343, gutter.y+gutter.height/2,{steps:12});
			await page.mouse.up();
			assert((await panel.boundingBox()).width < 370, 'Dragged panel should be narrow');
		}
		await overflow.waitFor();
		assert.equal((await overflow.boundingBox()).width,32);
		assert.equal((await overflow.boundingBox()).height,32);
		await checkSpacing();
		await selected(/Summary/);
		await heading('Saved source');
		if (!mobile) await checkControlTooltip(overflow, 'Mais abas');
		await overflow.click();
		await menu.getByRole('menuitem',{name:'Metrics',exact:true}).waitFor();
		await checkMenuBounds();
		assert.equal(await menu.getByRole('menuitem',{name:/^(Código|Visualização)[: ·]/}).count(),0);
		await page.screenshot({path:`logs/artifact-tabs-overflow-${viewport.width}.png`,animations:'disabled'});
		await menu.getByRole('menuitem',{name:'Reports',exact:true}).hover();
		await menu.getByRole('button',{name:'Fechar aba: Reports'}).click();
		assert.equal(await menu.getByRole('menuitem',{name:'Reports',exact:true}).count(),0);
		await plus.waitFor();
		await checkSpacing();
		await menu.getByRole('menuitem',{name:'Metrics',exact:true}).click();
		await heading('Edited Metrics');
		await previousPreview.waitForFunction(()=>window.testAudio?.state==='running');
		if (!mobile) {
			await page.waitForTimeout(400);
			assert.equal(await controlTips.count(),0,'Selecting a hidden tab must not leave a control tooltip');
		}
		const tab = panel.locator('[data-artifact-tab-kind="preview"]').filter({hasText:'Metrics'});
		if (!mobile) {
			await page.mouse.move(15,15);
			assert.equal(await tab.getByRole('button',{name:'Fechar aba: Metrics'}).evaluate(e=>getComputedStyle(e).opacity),'0');
			await tab.hover();
			assert.equal(await tab.getByRole('button',{name:'Fechar aba: Metrics'}).evaluate(e=>getComputedStyle(e).opacity),'1');
		}
		await tab.getByRole('button',{name:'Fechar aba: Metrics'}).click();
		assert.equal(await panel.getByRole('tab',{name:'Visualização: Metrics'}).count(),0);
		assert(previousPreview.isDetached(),'Closing the preview destroys its runtime');
		await add(/Metrics/);
		await heading('Edited Metrics');
		assert.equal(await input.inputValue(),'');
		for(let i=0;await panel.isVisible();i++){
			assert(i<8,'Closing all tabs should close the panel');
			const row=active.locator('..');
			if (!mobile) await row.hover();
			await row.locator('.tab-close').click();
		}
		await panel.waitFor({state:'hidden'});
		assert.equal(await cardWrapper.getAttribute('data-artifact-selected'),null);
		await card.click();
		await heading('Metrics');
		assert.deepEqual(errors, []);
		await context.close();
		console.log(`PASS artifact tabs: ${viewport.width}px`);
	}
} finally {
	await browser?.close();
	await new Promise(resolve=>server.httpServer.close(resolve));
}
