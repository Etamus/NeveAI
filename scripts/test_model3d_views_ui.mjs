import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const base = process.env.NEVE_TEST_ORIGIN ?? 'http://localhost:8080';
const png = await readFile('static/favicon.png');
const model = 'local/mobile-fixture';
const file = id => ({ id, url: id, name: id + '.png', type: 'file', content_type: 'image/png' });
const original = ['front', 'back', 'right', 'left'];
const saved = {currentId: 'mesh', messages: {
	input: {id: 'input', role: 'user', content: 'Create 3D model', parentId: null, childrenIds: ['mesh'], models: [model], files: original.map(file)},
	mesh: {id: 'mesh', role: 'assistant', content: '', done: true, parentId: 'input', childrenIds: [], model,
		statusHistory: [{action: 'model3d_generation', done: true, quality: 'high'}]}
}};
const browser = await chromium.launch();
try {
	const width = Number(process.env.NEVE_TEST_WIDTH ?? 390);
	const page = await browser.newPage({viewport: {width, height: 844}});
	page.on('pageerror', error => console.error(error));
	page.setDefaultTimeout(30000);
	await installMobileOfflineApi(page);
	await page.routeWebSocket('**/ws/socket.io/**', ws => {
		ws.send('0' + JSON.stringify({sid: 'test-engine', upgrades: [], pingInterval: 60000, pingTimeout: 20000, maxPayload: 1000000}));
		ws.onMessage(data => { if (String(data).startsWith('40')) ws.send('40{"sid":"test-session"}'); });
	});
	await page.route('**/api/config', r => r.fulfill({json: {name: 'Neve AI', default_models: model,
		features: {auth: false, enable_websocket: true, enable_model3d_generation: true}}}));
	await page.route('**/api/v1/chats/mesh-views', r => r.fulfill({json: {id: 'mesh-views', user_id: 'mobile-fixture-user',
		chat: {history: saved, title: 'Views', models: [model]}}}));
	await page.route('**/api/tasks/chat/**', r => r.fulfill({json: {task_ids: []}}));
	await page.route('**/api/v1/chats/new', r => r.fulfill({json: {id: 'test-new'}}));
	await page.route('**/api/chat/completions', r => r.fulfill({status: 400, json: {detail:'Intercepted mesh request'}}));
	await page.route('**/api/v1/files/?*', async r => {
		const req = r.request();
		const form = await new Response(req.postDataBuffer(), {headers: {'content-type': req.headers()['content-type']}}).formData();
		const uploaded = form.get('file');
		await r.fulfill({json: {id: uploaded.name.split('.')[0], filename: uploaded.name, meta: {content_type: uploaded.type, size: uploaded.size}}});
	});
	await page.route('**/files/*/process/status?*', r => r.fulfill({body: 'data: {"status":true}\n\n', contentType: 'text/event-stream'}));
	await page.route('**/files/*/content', r => r.fulfill({body: png, contentType: 'image/png'}));
	await page.addInitScript(() => localStorage.setItem('neveai.integration-suggestions.v1:mobile-fixture-user', '["model3d_generation"]'));
	const slots = root => root.locator('[data-model3d-view]');
	const checkCardFit = async root => {
		const issues = await slots(root).evaluateAll(rows => rows.flatMap(row => {
			const frame = row.parentElement.getBoundingClientRect();
			const range = document.createRange();
			range.selectNodeContents(row.lastElementChild);
			const text = range.getBoundingClientRect();
			const icon = row.firstElementChild.querySelector('svg, [aria-hidden="true"]');
			const b = icon?.getBoundingClientRect();
			const fits = r => r.left >= frame.left && r.right <= frame.right && r.top >= frame.top && r.bottom <= frame.bottom;
			return fits(text) && (!b || (b.width > 0 && fits(b) && b.right < text.left)) ? [] : [row.textContent.trim()];
		}));
		assert.deepEqual(issues, [], 'Labels and icons must fit without overlap');
	};
	const pick = async (slot, names) => {
		const [chooser] = await Promise.all([page.waitForEvent('filechooser'), slot.click()]);
		await chooser.setFiles(names.map(name => ({name: name + '.png', mimeType: 'image/png', buffer: png})));
	};
	const verify = async (action, ids, quality, sides) => {
		const request = page.waitForRequest(r => r.url().endsWith('/api/chat/completions'));
		await action();
		const body = (await request).postDataJSON();
		assert.equal(body.features.model3d_generation, true);
		assert.equal(body.features.model3d_quality, quality);
		assert.deepEqual(body.parent_message.files.map(f => f.url), ids);
		assert.deepEqual(body.parent_message.files.map(f => f.model3d_view), sides);
		const turn = body.messages.filter(m => m.role === 'user').at(-1);
		assert.deepEqual(turn.content.filter(p => p.type === 'image_url').map(p => p.image_url.url), ids);
	};
	await page.goto(base);
	await page.locator('[data-suggest-integration="model3d_generation"]').click();
	const composer = page.locator('#message-input-container');
	const composerSlots = slots(composer);
	const density = page.locator('#mesh-quality-dropdown-container > button');
	const slider = page.getByRole('slider', {name:/Qualidade de geração|Generation quality/i});
	await page.addInitScript(() => sessionStorage.removeItem('chat-input'));
	for (const [key, label] of [['ArrowRight', 'Baixa'], ['End', 'Alta'], ['Home', 'Padrão']]) {
		await density.click();
		await slider.press(key);
		await slider.press('Escape');
		assert.equal((await density.innerText()).trim(), label);
		await page.reload();
		await page.locator('[data-suggest-integration="model3d_generation"]').click();
		assert.equal((await density.innerText()).trim(), label, 'Reopened without the session draft');
	}
	assert.equal(await composerSlots.count(), 1);
	assert.equal(await composer.locator('[data-model3d-views]').evaluate(e=>e.clientHeight),72);
	await checkCardFit(composer);
	assert.match(await composerSlots.first().innerText(),/^(Adicionar|Add)$/i);
	const cardTop = () => composerSlots.first().evaluate(el => el.getBoundingClientRect().top);
	const emptyTop = await cardTop();
	await pick(composerSlots.first(), ['front']);
	await composerSlots.nth(1).waitFor();
	assert.equal(await cardTop(), emptyTop, 'Attaching the front view must not move the card vertically');
	assert.equal(await composerSlots.nth(1).getAttribute('data-mesh-side'), 'back');
	assert.equal((await composerSlots.nth(1).innerText()).trim(), '+');
	assert.equal(await composerSlots.nth(1).locator('svg').count(), 1);
	const iconGeometry = await composerSlots.nth(1).locator('svg').evaluate(svg => {
		const slot = svg.parentElement.getBoundingClientRect();
		const ink = svg.getBBox();
		const center = new DOMPoint(ink.x + ink.width / 2, ink.y + ink.height / 2).matrixTransform(svg.getScreenCTM());
		return { scale: svg.getBoundingClientRect().width / slot.width,
			dx: center.x - (slot.left + slot.width / 2), dy: center.y - (slot.top + slot.height / 2) };
	});
	assert(Math.abs(iconGeometry.scale - .8) < .02 && Math.abs(iconGeometry.dx) < .6 && Math.abs(iconGeometry.dy) < .6,
		'Upload drawing should be compact and centered: ' + JSON.stringify(iconGeometry));
	await composer.hover();
	await page.evaluate(async () => {
		const transfer = new DataTransfer();
		transfer.items.add(new File([await (await fetch('/static/favicon.png')).blob()], 'back.png', {type: 'image/png'}));
		document.body.dispatchEvent(new ClipboardEvent('paste', {clipboardData: transfer, bubbles: true, cancelable: true}));
	});
	await composerSlots.nth(2).waitFor();
	assert.equal(await cardTop(), emptyTop, 'Additional views must stay on the same baseline');
	await checkCardFit(composer);
	await verify(() => page.locator('#send-message-button').click(), original.slice(0, 2), 'standard', ['front','back']);

	await page.goto(base);
	await page.locator('[data-suggest-integration="model3d_generation"]').click();
	await pick(composerSlots.first(), ['front']);
	await composerSlots.nth(1).waitFor();
	assert.equal(await composerSlots.count(), 2);
	assert.equal(await composer.locator('[aria-haspopup]').and(composer.locator('[data-model3d-views] *')).count(), 0);
	await page.screenshot({path:'logs/model3d-side-blocks-'+width+'.png'});
	await pick(composerSlots.nth(1), ['right']);
	await composerSlots.nth(2).waitFor();
	await composer.locator('[data-mesh-side="right"]:enabled').waitFor();
	await composerSlots.evaluateAll(es=>{
		const transfer = new DataTransfer();
		const init = { dataTransfer:transfer, bubbles:true, cancelable:true };
		es[1].querySelector('img').dispatchEvent(new DragEvent('dragstart',init));
		es[2].dispatchEvent(new DragEvent('drop',init));
	});
	await composerSlots.nth(1).and(composer.locator('[data-mesh-side="right"]')).waitFor({timeout:2000});
	await verify(() => page.locator('#send-message-button').click(), ['front','right'], 'standard', ['front','right']);

	await page.goto(base + '/c/mesh-views');
	await verify(() => page.locator('.regenerate-response-button').click(), original, 'high', original.map(() => undefined));
	saved.messages.input.files = ['left','back'].map(side => ({...file(side), model3d_view:side}));
	await page.goto(base + '/c/mesh-views');
	await verify(() => page.locator('.regenerate-response-button').click(), ['left','back'], 'high', ['left','back']);
	saved.messages.input.files = original.map(file);
	await page.goto(base + '/c/mesh-views');
	await page.locator('.edit-user-message-button').click();
	const edit = page.locator('.user-message');
	assert.equal(await slots(edit).count(), 4);
	assert.deepEqual((await slots(edit).allInnerTexts()).map(s=>s.trim()), ['Frente','Trás','Direita','Esquerda']);
	await checkCardFit(edit);
	const back = slots(edit).nth(1);
	await back.hover();
	await back.locator('..').locator('[data-attachment-remove]').click();
	assert.equal(await slots(edit).nth(1).getAttribute('data-mesh-side'), 'right');
	const last = slots(edit).nth(3);
	await last.locator('img').waitFor({state:'detached'});
	assert.equal(await last.getAttribute('data-mesh-side'), 'back');
	await last.evaluate(async el => {
		const transfer = new DataTransfer();
		transfer.items.add(new File([await (await fetch('/static/favicon.png')).blob()], 'new-back.png', {type:'image/png'}));
		el.dispatchEvent(new DragEvent('drop', {dataTransfer:transfer, bubbles:true, cancelable:true}));
	});
	await last.locator('img').waitFor();
	await pick(slots(edit).nth(1), ['new-right']);
	await slots(edit).nth(3).locator('img').waitFor();
	await page.waitForFunction(()=>document.querySelectorAll('.user-message [data-model3d-view]:enabled img').length===4);
	await slots(edit).evaluateAll(es=>{
		const init = {dataTransfer:new DataTransfer(), bubbles:true, cancelable:true};
		es[3].querySelector('img').dispatchEvent(new DragEvent('dragstart',init));
		es[0].dispatchEvent(new DragEvent('drop',init));
	});
	await verify(() => page.locator('#confirm-edit-message-button').click(), ['new-back', 'new-right', 'left', 'front'], 'high', ['front','right','left','back']);
	await page.goto(base + '/?temporary-chat=true');
	await composer.waitFor();
	if (!(await composerSlots.count())) {
		await page.locator('#input-menu-button').click();
		await page.locator('.composer-integrations-menu').getByText(/^(Criar modelo|Create (a )?(3D )?model)$/i).last().click();
	}
	await pick(composerSlots.first(), ['only']);
	const inlineRequest = page.waitForRequest(r => r.url().endsWith('/api/chat/completions'));
	await page.locator('#send-message-button').click();
	const inline = (await inlineRequest).postDataJSON();
	assert.equal(inline.parent_message.files.length, 1);
	assert.equal(inline.parent_message.files[0].model3d_view, 'front');
	assert.match(inline.parent_message.files[0].url, /^data:image\/png;base64,/);
	assert.deepEqual(inline.messages.at(-1).content.filter(part => part.type === 'image_url'),
		[{type:'image_url', image_url:{url:inline.parent_message.files[0].url}}]);
	console.log('PASS', width, 'mesh slots, picker, paste, drop, middle removal, front/back and front/right pairs, four-view regeneration and edit');
} finally { await browser.close(); }
