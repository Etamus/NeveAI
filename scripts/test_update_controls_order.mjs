import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { chromium } from 'playwright';
import sirv from 'sirv';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', { single:true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
let browser;
try {
	browser = await chromium.launch(process.env.TEST_BROWSER ? { executablePath:process.env.TEST_BROWSER } : { channel:'msedge' });
	const page = await browser.newPage({ viewport:{ width:1280, height:800 }, locale:'pt-BR' });
	page.setDefaultTimeout(8000);
	await installMobileOfflineApi(page);
	await page.addInitScript(() => localStorage.setItem('neveai.language', 'pt-BR'));
	let restarts = 0;
	let job = { status:'idle' };
	await page.route('**/api/version/updates', r => r.fulfill({ json:{
		current_tag:'v3.7.52', latest_tag:'v9.0.0', neve_update_available:true, update_available:true,
		llama_cpp:{ current_tag:'b1', latest_tag:'b2', update_available:true }
	} }));
	await page.route('**/api/updater/**', r => {
		const action = new URL(r.request().url()).pathname.split('/').at(-1);
		if (action === 'download') {
			assert.deepEqual(r.request().postDataJSON().targets, ['neve', 'llama']);
			job = { id:'fixture', status:'downloading', targets:['neve','llama'], components:{
				neve:{ progress:0, phase:'Baixando neve.zip', indeterminate:true, bytes:3*1048576 },
				llama:{ progress:0, phase:'Waiting for Neve' }
			} };
		}
		if (action === 'restart') { restarts++; job = { ...job, status:'applying', components:{
			neve:{ progress:38, phase:'Aplicando arquivos do NeveAI' }, llama:{ progress:0, phase:'Aguardando' }
		} }; }
		return r.fulfill({ json:job });
	});
	await page.goto('http://127.0.0.1:' + server.address().port);
	await page.getByRole('button', {name:/Usuário|User menu/i}).click();
	await page.getByRole('menuitem').filter({ hasText:'Configurações' }).click();
	await page.getByRole('tab', {name:'Atualizações'}).click();
	const panel = page.locator('#tab-updates');
	const neve = panel.locator('[data-update-component="neve"]');
	const llama = panel.locator('[data-update-component="llama"]');
	await panel.getByRole('button', {name:'Atualizar tudo'}).click();
	await neve.getByText('3.0 MB', {exact:true}).waitFor();
	await llama.getByText('Aguardando o Neve', {exact:true}).waitFor();
	assert.equal(await neve.locator('progress').getAttribute('value'), null);
	job = { ...job, status:'ready' };
	const restart = panel.getByRole('button', {name:'Reiniciar agora', exact:true});
	await restart.waitFor();
	assert.equal(await panel.locator('article button').count(), 0);
	await restart.click();
	await neve.getByText('Aplicando arquivos do NeveAI', {exact:true}).waitFor();
	assert.equal(await neve.locator('progress').getAttribute('value'), '38');
	assert.equal(await llama.locator('progress').getAttribute('value'), '0');
	assert.equal(restarts, 1);
	await page.screenshot({path:'logs/update-controls-order.png'});
	console.log('Neve first, unknown download length, single restart and separate installation progress passed');

	await page.route('**/api/v1/folders/', r => r.fulfill({json:[{id:'project',name:'Projeto de teste'}]}));
	const model = 'local/mobile-fixture';
	await page.route('**/api/v1/chats/move-fixture', r => r.fulfill({json:{
		id:'move-fixture', title:'Teste', chat:{ models:[model], history:{ currentId:'u', messages:{
			u:{ id:'u',role:'user',content:'Teste',childrenIds:[],parentId:null,timestamp:1700000000 }
		} } }
	} }));
	await page.goto('http://127.0.0.1:' + server.address().port + '/c/move-fixture');
	await page.locator('#chat-context-menu-button').click();
	const download = page.getByRole('menuitem', {name:'Baixar', exact:true});
	const plainText = page.getByRole('menuitem', {name:/\.txt/});
	await download.hover();
	await plainText.waitFor();
	const downloadTrigger = await download.boundingBox();
	const downloadPanel = await plainText.locator('..').boundingBox();
	const entryY = downloadTrigger.y + downloadTrigger.height / 2;
	await page.mouse.move(downloadPanel.x + downloadPanel.width / 2, entryY, {steps:16});
	assert(await plainText.isVisible(), 'Download stays open across the gap');
	await page.mouse.move(30, 790);
	await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
	assert.equal(await plainText.isVisible(), false, 'Download closes without an exit delay');
	await download.focus();
	await page.keyboard.press('ArrowRight');
	await plainText.waitFor();
	await page.keyboard.press('ArrowRight');
	await page.waitForFunction(id => document.getElementById(id)?.contains(document.activeElement),
		await download.getAttribute('aria-controls'));
	await page.keyboard.press('ArrowLeft');
	await plainText.waitFor({state:'hidden'});
	console.log('Download submenu closes immediately and supports mouse and keyboard navigation');

	const move = page.getByRole('menuitem', {name:'Mover', exact:true});
	const project = page.getByRole('menuitem', {name:'Projeto de teste', exact:true});
	await move.hover();
	await project.waitFor();
	const trigger = await move.boundingBox();
	const submenu = await project.locator('..').boundingBox();
	assert(submenu.x + submenu.width < trigger.x, 'The submenu must have a gap on the left of Move');
	await page.mouse.move(trigger.x + trigger.width / 2, trigger.y + trigger.height / 2);
	await page.mouse.move(submenu.x + submenu.width / 2, trigger.y + trigger.height / 2, {steps:16});
	assert(await project.isVisible());
	await page.mouse.move(30, 790);
	await project.waitFor({state:'hidden',timeout:700});
	console.log('Move submenu is usable and closes on pointer exit');

	await page.goto('http://127.0.0.1:' + server.address().port);
	const closeSidebar = page.getByRole('button', {name:'Fechar barra lateral', exact:true});
	const rail = page.locator('.sidebar-compact');
	if (await rail.isVisible()) await rail.getByRole('button',{name:'Abrir barra lateral',exact:true}).click();
	await closeSidebar.waitFor();
	const centers = async sidebar => {
		return sidebar.locator('a[aria-label="Novo chat"] svg, button[aria-label="Buscar"] svg, button[aria-label="Modelos"] svg, a[aria-label="Biblioteca"] svg, img[alt="Abrir menu de perfil do usuário"]').evaluateAll(nodes =>
			nodes.map(node => {const box = node.getBoundingClientRect(); return [box.x + box.width/2, box.y + box.height/2];}));
	};
	const openSidebar = page.locator('#sidebar[data-state="true"]');
	const searchInk = sidebar => sidebar.locator('button[aria-label="Buscar"] svg path').evaluate(path => {
		const box = path.getBBox();
		const top = new DOMPoint(box.x, box.y).matrixTransform(path.getScreenCTM());
		const style = getComputedStyle(path);
		return { x:top.x, y:top.y, stroke:style.stroke, width:style.strokeWidth };
	});
	const before = await centers(openSidebar);
	const openInk = await searchInk(openSidebar);
	await page.screenshot({path:'logs/sidebar-search-open.png', clip:{x:0,y:68,width:220,height:100}});
	await closeSidebar.hover();
	await page.getByRole('tooltip',{name:'Fechar barra lateral'}).waitFor();
	await closeSidebar.click();
	await rail.waitFor();
	await page.waitForTimeout(450);
	assert.equal(await page.getByRole('tooltip',{name:'Abrir barra lateral'}).count(),0);
	const after = await centers(rail);
	const closedInk = await searchInk(rail);
	await page.screenshot({path:'logs/sidebar-search-closed.png', clip:{x:0,y:68,width:220,height:100}});
	console.log('Search ink geometry:', JSON.stringify({openInk,closedInk}));
	assert(Math.abs(openInk.y - closedInk.y - 1) <= .25, 'Only the compact search drawing moves up one pixel');
	assert.equal(closedInk.stroke, await rail.evaluate(el => getComputedStyle(el).color));
	assert.equal(closedInk.width, openInk.width);
	assert.equal(before.length, 5);
	assert.equal(after.length, 5);
	for (const [i, [x,y]] of before.entries()) {
		assert(Math.abs(x-after[i][0]) <= 1 && Math.abs(y-after[i][1]) <= 1, JSON.stringify({before,after}));
	}
	await rail.getByRole('button',{name:'Abrir barra lateral',exact:true}).hover();
	await page.getByRole('tooltip',{name:'Abrir barra lateral'}).waitFor();
	await page.mouse.move(600,500);
	await page.getByRole('tooltip',{name:'Abrir barra lateral'}).waitFor({state:'hidden'});
	const avatar = rail.locator('img[alt="Abrir menu de perfil do usuário"]');
	await avatar.hover();
	await page.waitForFunction(() => {
		const image = document.querySelector('.sidebar-compact img');
		return image && getComputedStyle(image).filter.includes('brightness(1.1)');
	});
	assert.equal(await avatar.locator('../..').evaluate(el => getComputedStyle(el).backgroundColor), 'rgba(0, 0, 0, 0)');
	await page.mouse.move(600,500);
	const temporary = page.locator('#temporary-chat-button');
	await temporary.click();
	assert.equal(await temporary.getAttribute('aria-pressed'),'true');
	assert.equal(await temporary.locator('svg').getAttribute('fill'),'currentColor');
	assert.equal(await temporary.locator('path').count(),1);
	await page.screenshot({path:'logs/sidebar-compact-temporary.png'});
	console.log('Compact sidebar icons stay aligned; tooltip and filled temporary chat icon passed');
} finally {
	await browser?.close();
	await new Promise(resolve => server.close(resolve));
}
