import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { chromium } from 'playwright';
import sirv from 'sirv';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', { single: true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
let browser;
try {
	browser = await chromium.launch(process.env.TEST_BROWSER ? { executablePath: process.env.TEST_BROWSER } : {});
	const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
	page.setDefaultTimeout(8000);
	await installMobileOfflineApi(page);
	await page.addInitScript(() => {
		localStorage.token = 'fixture';
		localStorage.setItem('neveai.language', 'pt-BR');
		localStorage.setItem('theme', 'light');
	});
	const records = [
		{ id: 'pasted', name: 'Texto colado', pastedText: true, content_type: 'text/plain', text: '  Original pasted text\n\n  Second line' },
		{ id: 'plain', name: 'manual.txt', content_type: 'text/plain', text: 'Plain text after sending' },
		{ id: 'subtitle', name: 'captions.vtt', content_type: 'text/vtt', text: 'WEBVTT\n\nSubtitle after sending' },
		{ id: 'markdown', name: 'guide.md', content_type: 'text/markdown', text: '# Markdown after sending', extracted: true },
		{ id: 'sheet', name: 'table.csv', content_type: 'text/csv', text: 'Column\nCSV after sending' }
	];
	const files = records.map(({text, extracted, ...file}) => ({...file, type: 'file', status: 'uploaded', file: {data: {status: 'completed'}}}));
	await page.route('**/api/v1/chats/file-preview', route => route.fulfill({json:{
		id: 'file-preview', title: 'Test attachment', chat: { models:['local/mobile-fixture'],
			history: { currentId: 'question', messages: { question: {
				id: 'question', role: 'user', parentId: null, childrenIds: [], timestamp: 1700000000, content: 'Check attachment', files
			} } } }
	}}));
	const rawReads = [];
	await page.route('**/api/v1/files/**', route => {
		const [id, resource] = new URL(route.request().url()).pathname.split('/').slice(4);
		const record = records.find(file => file.id === id);
		if (!record) return route.fallback();
		if (resource === 'content') {
			assert.equal(route.request().headers().authorization, 'Bearer fixture');
			rawReads.push(id);
			return route.fulfill({ contentType: record.content_type, body: record.text });
		}
		return route.fulfill({json:{filename:record.name, meta:{content_type:record.content_type}, data:record.extracted ? {content:record.text} : {}}});
	});
	await page.goto(`http://127.0.0.1:${server.address().port}/c/file-preview`);
	const more = page.locator('#chat-context-menu-button');
	await more.hover();
	const tip = page.getByRole('tooltip', {name:'Mais', exact:true});
	await tip.waitFor();
	assert.equal(await tip.evaluate(node => node.closest('[data-tippy-root]').parentElement === document.body), true);
	assert(Number(await tip.evaluate(node => getComputedStyle(node.closest('[data-tippy-root]')).zIndex)) > 999999999);
	await more.click();
	await page.locator('[data-neve-chat-more-menu]').waitFor();
	await page.keyboard.press('Escape');
	const actions = page.locator('.chat-navbar-actions');
	for (const width of [1280, 390]) {
		await page.setViewportSize({width, height:800});
		const gap = await actions.evaluate(el => parseFloat(getComputedStyle(el).columnGap));
		assert(gap >= 4 && gap <= 5, `Unexpected navbar spacing: ${gap}px`);
	}
	await page.setViewportSize({width:1280, height:800});
	for (const [index, record] of records.entries()) {
		const card = page.locator('#message-question').getByRole('button', {name: record.name});
		assert.equal(await card.locator('svg').first().evaluate(svg => getComputedStyle(svg).color), 'rgb(0, 0, 0)');
		await card.click();
		const modal = page.locator('.file-preview-window');
		await modal.getByText(record.text.split('\n').at(-1).replace(/^# /, '').trim(), {exact: index >= 3}).waitFor();
		if (!index) {
			assert.match(await modal.locator('.file-preview-surface').innerText(), /Original pasted text\n\n  Second line/);
			await page.screenshot({path:'logs/sent-clipboard-preview.png'});
		}
		await page.keyboard.press('Escape');
		await modal.waitFor({state:'hidden'});
	}
	assert.deepEqual(rawReads, ['pasted','plain','subtitle','sheet']);
	console.log('Saved clipboard, TXT, VTT, Markdown and CSV previews; authenticated downloads and top-right tooltip passed.');

	const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/l1sAAAAASUVORK5CYII=', 'base64');
	await page.route('**/api/v1/files/slot-image/**', route => route.fulfill({contentType:'image/png', body:png}));
	await page.route('**/api/v1/video-edit/media/slot-video/thumbnail', route => route.fulfill({contentType:'image/png', body:png}));
	const holdResponse = (path, json) => {
		let release;
		const gate = new Promise(resolve => { release = resolve; });
		return page.route(path, async route => {
			if (route.request().method() !== 'POST') return route.fallback();
			await gate;
			return route.fulfill({json});
		}).then(() => release);
	};
	await page.route('**/api/config', route => route.fulfill({json:{
		name:'Neve AI', version:'3.7.84', default_models:'local/mobile-fixture',
		features:{auth:false, enable_websocket:false, enable_stable_diffusion:true, enable_video_generation:true},
		file:{max_file_count:10}
	}}));
	await page.goto(`http://127.0.0.1:${server.address().port}`);
	const composerFile = {id:'preview-focus', filename:'preview-focus.txt',
		meta:{content_type:'text/plain'}, data:{content:'Composer preview fixture', status:'completed'}};
	await page.route('**/api/v1/files/?**', route => route.request().method() === 'POST'
		? route.fulfill({json:composerFile}) : route.fallback());
	await page.route('**/api/v1/files/preview-focus', route => route.fulfill({json:composerFile}));
	await page.route('**/api/v1/files/preview-focus/process/status?**', route =>
		route.fulfill({contentType:'text/event-stream', body:'data: {"status":"completed"}\n\n'}));
	await page.locator('input[type="file"][multiple][hidden]').first().setInputFiles({
		name:'preview-focus.txt', mimeType:'text/plain', buffer:Buffer.from('Composer preview fixture')
	});
	const tile = page.locator('.composer-file-tile').filter({hasText:'preview-focus.txt'});
	const opener = tile.getByRole('button', {name:'preview-focus.txt'});
	const remove = tile.locator('[data-attachment-remove]');
	const preview = page.locator('.file-preview-window');
	const verifyFocusReturn = async () => {
		await preview.waitFor({state:'hidden'});
		await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'preview-focus.txt');
	};
	await opener.click();
	await preview.getByText('Composer preview fixture').waitFor();
	await preview.locator('[data-mobile-modal-close]').click();
	await verifyFocusReturn();
	assert.equal(await remove.isVisible(), false, 'Mouse focus returned from the preview must not reveal Remove');
	await opener.hover();
	assert.equal(await remove.isVisible(), true);
	await opener.click();
	await preview.getByText('Composer preview fixture').waitFor();
	await page.mouse.move(25, 450);
	await page.keyboard.press('Escape');
	await verifyFocusReturn();
	assert.equal(await remove.isVisible(), false, 'Escape does not turn a pointer-opened preview into a keyboard-focused tile');
	await page.keyboard.press('Enter');
	await preview.getByText('Composer preview fixture').waitFor();
	await page.keyboard.press('Escape');
	await verifyFocusReturn();
	const keyboardState = () => remove.evaluate(node => ({
		visibility:getComputedStyle(node).visibility, tile:node.parentElement.className,
		openerFocused:node.previousElementSibling === document.activeElement,
		openerFocusVisible:node.previousElementSibling?.matches(':focus-visible'),
		active:document.activeElement?.getAttribute('aria-label')
	}));
	const beforeTab = await keyboardState();
	await page.keyboard.press('Tab');
	assert(await remove.evaluate(node => node === document.activeElement),
		`Keyboard users can tab to Remove: ${JSON.stringify([beforeTab, await keyboardState()])}`);
	await page.keyboard.press('Enter');
	await tile.waitFor({state:'detached'});
	console.log('Composer preview preserves focus without leaving Remove visible after a mouse click.');

	const integrations = page.locator('.composer-more-trigger:visible');
	const checkCentered = async slot => {
		const label = slot.getByText('Enviando...');
		await label.waitFor();
		const offset = await label.evaluate(node => {
			const range = document.createRange();
			range.selectNodeContents(node);
			const text = range.getBoundingClientRect();
			const box = node.closest('button').getBoundingClientRect();
			return [text.x + text.width / 2 - box.x - box.width / 2, text.y + text.height / 2 - box.y - box.height / 2];
		});
		assert(offset.every(delta => Math.abs(delta) <= 1), JSON.stringify(offset));
	};
	await integrations.click();
	await page.getByRole('button', {name:/Criar imagem/i}).first().click();
	await page.locator('#image-mode-dropdown-container button').click();
	await page.locator('[data-image-mode="restore"]').click();
	const imageSlot = page.locator('[data-image-slot="base"]');
	await imageSlot.getByText('Adicionar').waitFor();
	const releaseImage = await holdResponse('**/api/v1/files/?**', {
		id:'slot-image', filename:'reference.png', meta:{content_type:'image/png'}, data:{status:'completed'}
	});
	try {
		await page.locator('input[aria-label="Adicionar imagem ao slot"]').setInputFiles({name:'reference.png', mimeType:'image/png', buffer:png});
		await checkCentered(imageSlot);
		assert.equal(await imageSlot.getAttribute('aria-busy'), 'true');
	} finally { releaseImage(); }
	await imageSlot.getByText('Enviando...').waitFor({state:'hidden'});
	await integrations.click();
	await page.getByRole('button', {name:/Criar v\u00eddeo/i}).first().click();
	await page.locator('#video-mode-dropdown-container button').click();
	await page.getByRole('menuitemradio', {name:'Neve Studio'}).click();
	const videoSlot = page.locator('[data-video-edit-slots] button').first();
	await videoSlot.getByText('Adicionar').waitFor();
	const releaseVideo = await holdResponse('**/api/v1/video-edit/media', {
		id:'slot-video', name:'reference.mp4', duration:2, width:640, height:360, audio:false, video:true
	});
	try {
		await page.locator('#message-input-container input[accept^="video/*,.mkv"]').setInputFiles({
			name:'reference.mp4', mimeType:'video/mp4', buffer:Buffer.from('video fixture')
		});
		await checkCentered(videoSlot);
		assert.equal(await videoSlot.getAttribute('aria-busy'), 'true');
	} finally { releaseVideo(); }
	await videoSlot.getByText('reference.mp4').waitFor();
	console.log('Neve Image and Neve Studio show the upload label only while pending.');
} finally {
	await browser?.close();
	await new Promise(resolve => server.close(resolve));
}
