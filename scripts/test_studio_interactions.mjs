// --build serves build/ on a temporary loopback port. --dev uses local source.
// Without either flag, use NEVE_TEST_ORIGIN (default: http://localhost:8080).
import assert from 'node:assert/strict';
import { createServer as createHttpServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const media = await readFile(new URL('./fixtures/studio-timeline.webm', import.meta.url));
const asset = { id: '00000000000000000000000000000001', fileId: 'fixture-file', name: 'studio-timeline.webm',
	duration: 6, width: 64, height: 48, fps: 10, audio: true, browserReady: true };
const labels = {
	Dialogue: ['Transcribe speech', 'Identify speakers', 'Translate captions', 'Cut silence'],
	Video: ['Extend scenes', 'Erase objects', 'Balance color', 'Enhance video', 'Interpolate frames'],
	Audio: ['Isolate voice', 'Remove vocals']
};
const button = (root, name) => root.getByRole('button', { name, exact: true });
let server, staticServer, browser;
try {
	let origin = process.env.NEVE_TEST_ORIGIN || 'http://localhost:8080';
	if (process.argv.includes('--build')) {
		const { default: sirv } = await import('sirv');
		staticServer = createHttpServer(sirv('build', { single: true }));
		await new Promise((resolve, reject) => staticServer.once('error', reject).listen(0, '127.0.0.1', resolve));
		origin = 'http://127.0.0.1:' + staticServer.address().port;
	} else if (process.argv.includes('--dev')) {
		const { createServer } = await import('vite');
		const { sveltekit } = await import('@sveltejs/kit/vite');
		server = await createServer({ configFile: false, plugins: [sveltekit()], cacheDir: 'node_modules/.vite-studio-smoke',
			define: { APP_VERSION: '"fixture"', APP_BUILD_HASH: '"fixture"', __NEVE_ARTIFACT_VERSION__: '"fixture"' },
			server: { port: 0, host: '127.0.0.1', hmr: false,
				watch: { ignored: ['**/logs/**','**/.desktop/**','**/backend/**','**/models/**','**/.cache/**','**/static/**','**/build/**'] } },
			logLevel: 'error' });
		await server.listen();
		origin = 'http://127.0.0.1:' + server.httpServer.address().port;
	}
	browser = await chromium.launch({ executablePath: process.env.NEVE_TEST_BROWSER });
	const page = await browser.newPage({ viewport: { width: 1440, height: 950 }, locale: 'en-US', serviceWorkers: 'block' });
	page.setDefaultTimeout(12000);
	const assists = [], unexpected = [], errors = [];
	page.on('pageerror', err => { errors.push(err.message); console.error(err.message); });
	await page.addInitScript(() => localStorage.setItem('neveai.language', 'en-US'));
	await installMobileOfflineApi(page);
	await page.routeWebSocket('**/ws/**', ws => ws.close());
	await page.route('**/api/v1/video-edit/**', route => {
		const req = route.request(), path = new URL(req.url()).pathname.split('/video-edit/')[1];
		if (path === 'clip-tools' && req.method() === 'GET')
			return route.fulfill({ json: ['remaster', 'fps60', 'vocals', 'instrumental', 'erase', 'extend'] });
		if (path === 'media' && req.method() === 'POST') return route.fulfill({ json: asset });
		if (req.method() === 'GET' && path === 'media/' + asset.id)
			return route.fulfill({ contentType: 'video/webm', body: media });
		if (path === 'media/' + asset.id + '/waveform') return route.fulfill({ json: { samples: Array(60).fill(.4) } });
		if (path === 'media/' + asset.id + '/thumbnail') return route.fulfill({ contentType: 'image/svg+xml',
			body: '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="48"><rect width="64" height="48" fill="teal"/></svg>' });
		if (req.method() === 'POST' && path === 'assist' && req.postDataJSON().operation === 'speakers') {
			const payload = req.postDataJSON(), { start } = payload.clips[payload.index];
			assists.push(payload);
			return route.fulfill({ json: { cues: [{ start: start + .15, end: start + .85, text: 'Fixture cue', speaker: 1 }] } });
		}
		unexpected.push(req.method() + ' ' + path);
		return route.fulfill({ status: 409, json: { detail: 'Unexpected Studio request' } });
	});

	await page.goto(origin, { waitUntil: 'domcontentloaded' });
	await page.locator('.composer-more-trigger').click({ timeout: 90000 });
	await page.locator('.composer-integrations-menu').getByText(/^Create (a )?video$/i).last().click();
	await button(page, 'Video mode').click();
	await page.getByRole('menuitemradio', { name: 'Neve Studio' }).click();
	await page.getByLabel('Import video', { exact: true }).and(page.locator('input')).setInputFiles({
		name: asset.name, mimeType: 'video/webm', buffer: media
	});
	await page.locator('[data-video-edit-slots]').getByText(asset.name, { exact: true }).waitFor();
	await page.locator('[data-video-mode-edit]').click();
	const editor = page.getByRole('region', { name: 'Neve Studio', exact: true });
	const tools = editor.getByRole('region', { name: 'Tools', exact: true });
	const categories = tools.getByRole('navigation'), cards = tools.locator('.studio-tool-grid');
	const key = id => editor.locator('[data-key="' + id + '"]');
	const selected = () => editor.locator('[data-key][aria-pressed=true]').evaluateAll(nodes => nodes.map(n => n.dataset.key).sort());
	const checkSelection = async (...keys) => assert.deepEqual(await selected(), keys.sort());
	const select = (id, ...modifiers) => key(id).click({ modifiers });
	const openTools = () => button(editor.locator('.edit-tabs'), 'Resources').click();
	assert.deepEqual(await categories.getByRole('button').evaluateAll(nodes => nodes.map(n => n.ariaLabel)), ['Video', 'Audio', 'Dialogue']);
	assert.equal(await button(categories, 'Video').getAttribute('aria-pressed'), 'true');
	assert.deepEqual(await categories.locator('.category-icon').evaluateAll(nodes => nodes.map(node =>
		getComputedStyle(node).maskImage.split('/').pop().split('"')[0])), ['506774-video-1.svg','496819-audio-square.svg','497294-message-text-1.svg']);
	const railBox = await categories.boundingBox(), panelBox = await tools.boundingBox(), gridBox = await cards.boundingBox();
	assert.ok(Math.abs((railBox.x - panelBox.x) - (gridBox.x - railBox.x - railBox.width)) <= 1, 'Rail insets should match');
	for (const [name, expected] of Object.entries(labels)) {
		await button(categories, name).click();
		assert.deepEqual(await categories.locator('[aria-pressed=true]').evaluateAll(nodes => nodes.map(n => n.ariaLabel)), [name]);
		assert.deepEqual(await cards.getByRole('button').allInnerTexts(), expected);
	}
	await select('video:0');
	await button(categories, 'Video').click();
	await button(cards, 'Extend scenes').click();
	const extend = page.getByRole('dialog').filter({ has: page.getByRole('heading', { name: 'Extend scene', exact: true }) });
	await button(extend, 'Cancel').click();
	console.log('PASS category membership, order, and extension dialog');

	// Split through the rendered timeline. No injected component state.
	const splitAt = [];
	for (const [id, fraction] of [['video:0', 1/3], ['video:1', .5]]) {
		const box = await key(id).boundingBox();
		await key(id).click({ position: { x: box.width * fraction, y: box.height * .5 } });
		splitAt.push(Number(await editor.locator('.edit-ruler').getAttribute('aria-valuenow')));
		await button(editor, 'Split at playhead').click();
	}
	await select('video:0');
	await select('video:2', 'Shift');
	await checkSelection('video:0', 'video:1', 'video:2');
	await select('video:1', 'Control');
	await checkSelection('video:0', 'video:2');
	async function gates({ video = false, audio = false, caption = false }) {
		for (const [category, names] of Object.entries(labels)) {
			await button(categories, category).click();
			assert.deepEqual(await cards.getByRole('button').evaluateAll(nodes => nodes.map(n => [n.innerText, !n.disabled])),
				names.map(name => [name, name === 'Translate captions' ? caption : category === 'Video' ? video : audio]),
				category + ' gates with ' + (await selected()).join(','));
		}
	}
	await gates({ video: true });
	await button(categories,'Video').click();
	const frames=[], processed=[], discarded=[];
	const masks=[1,2].map(x=>Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2"><rect width="'+x+'" height="2"/></svg>').toString('base64'));
	await page.route('**/video-edit/media/*/selection',route=>{
		frames.push(route.request().postDataJSON().start);
		return route.fulfill({json:{mask:'data:image/svg+xml;base64,'+masks[frames.length-1]}});
	});
	await page.route('**/video-edit/media/*/process',route=>{
		processed.push(route.request().postDataJSON());
		return processed.length===1 ? route.fulfill({json:{...asset,id:'00000000000000000000000000000002'}}) :
			route.fulfill({status:422,json:{detail:'Second target failed'}});
	});
	await page.route('**/video-edit/discard',route=>{
		discarded.push(route.request().postDataJSON().media); return route.fulfill({json:{}});
	});
	await button(cards,'Erase objects').click();
	for(let i=0;i<2;i++){
		assert.equal(await button(editor,'Apply').count(),0,'each occurrence needs a fresh mask');
		await button(editor,'Select what to erase').click();
		await button(editor,'Apply').click();
	}
	await editor.locator('.edit-monitor-loading').waitFor({state:'hidden'});
	await checkSelection('video:0','video:2');
	assert.deepEqual(processed.map(p=>p.selection),masks);
	assert.deepEqual(processed.map(p=>p.anchor),frames);
	assert(frames[0]<splitAt[0]+.01 && frames[1]>=splitAt[1]-.01);
	assert.equal(new Set(processed.map(p=>p.requestId)).size,2);
	assert.deepEqual(discarded,[['00000000000000000000000000000002']]);
	console.log('PASS fresh masks on same-source cuts, distinct request IDs, atomic failure and derived cleanup');
	await select('audio:1');
	await select('audio:2', 'Shift');
	await checkSelection('audio:1', 'audio:2');
	await gates({ audio: true });

	await button(categories, 'Dialogue').click();
	const identify = button(cards, 'Identify speakers');
	const dialog = page.getByRole('dialog').filter({ has: page.getByRole('heading', { name: 'Identify speakers', exact: true }) });
	const count = button(dialog, 'Number of speakers');
	await identify.click();
	await count.click();
	assert.deepEqual(await dialog.getByRole('menuitemradio').allTextContents().then(a => a.map(s => s.trim())), ['Automatic','1','2','3','4','5']);
	await dialog.getByRole('menuitemradio', { name: '5', exact: true }).click();
	await button(dialog, 'Cancel').click();
	await dialog.waitFor({ state: 'hidden' });
	assert.equal(assists.length, 0);
	for (const choice of ['2', 'Automatic']) {
		await identify.click();
		assert.equal((await count.innerText()).trim(), 'Automatic');
		if (choice !== 'Automatic') {
			await count.click();
			await dialog.getByRole('menuitemradio', { name: choice, exact: true }).click();
		}
		const before = assists.length;
		await button(dialog, 'Identify').click();
		await editor.locator('.edit-speakers').waitFor();
		const sent = assists.slice(before);
		assert.equal(sent.length, 1);
		const span = sent[0].clips[sent[0].index];
		const [start,end] = choice === '2' ? [splitAt[0],asset.duration] : [0,splitAt[0]];
		assert.equal(span.asset,asset.id);
		assert(Math.abs(span.start-start)<.011 && Math.abs(span.end-end)<.011, 'Selected source span: '+JSON.stringify(span));
		for (const p of sent) {
			assert.equal(Object.hasOwn(p, 'speakerCount'), choice !== 'Automatic');
			if (choice !== 'Automatic') assert.equal(p.speakerCount, 2);
		}
		await openTools();
		assert.equal(await button(categories, 'Video').getAttribute('aria-pressed'), 'true');
		await button(categories, 'Dialogue').click();
		await select('audio:0');
	}
	console.log('PASS speaker cancel/reset, explicit and Auto payloads, selected audio targets');

	const positions = () => editor.locator('[data-key]').evaluateAll(nodes =>
		Object.fromEntries(nodes.map(n => [n.dataset.key, n.getBoundingClientRect().left])));
	const lane0 = editor.locator('[data-video-lane="0"]'), lane = await lane0.boundingBox();
	await lane0.click({ position: { x: lane.width - 20, y: 15 } });
	await checkSelection();
	await gates({ video: true, audio: true, caption: true });
	await select('video:1');
	await checkSelection('audio:1','video:1');
	await select('video:1');
	await checkSelection('audio:1','video:1');
	await select('audio:1');
	await checkSelection('audio:1');
	await select('video:1');
	await select('audio:1','Control');
	await checkSelection('video:1');
	const beforeSingle = await positions(), newLane = editor.getByRole('region', { name: 'New video track', exact: true });
	const nativeEvents = await page.evaluateHandle(() => {
		const events = [];
		for (const type of ['dragstart','drop']) document.addEventListener(type, e =>
			events.push([type, e.target.closest('[aria-label]')?.ariaLabel, e.defaultPrevented]), { once: true });
		return events;
	});
	const src = await key('video:1').boundingBox(), dst = await newLane.boundingBox();
	const midX = src.x + src.width * .65, midY = src.y + src.height * .5;
	await page.mouse.move(midX, midY);
	await page.mouse.down();
	await page.mouse.move(midX + 12, midY, { steps: 4 });
	await page.mouse.move(dst.x + 51, dst.y + dst.height / 2, { steps: 6 });
	await page.mouse.move(dst.x + 52, dst.y + dst.height / 2);
	await page.mouse.up();
	assert.equal(await editor.locator('[data-video-lane="1"] [data-key]').count(), 1,
		'native drop on new video lane: ' + JSON.stringify(await nativeEvents.jsonValue()));
	await button(editor, 'Undo').click();
	assert.deepEqual(await positions(), beforeSingle, 'single-clip move must undo independently');
	console.log('PASS no-selection gates and native single-clip move to a new lane with Undo');
	await select('caption:0');
	await gates({ caption: true });
	await select('video:1');
	await select('caption:0', 'Shift');
	const group = ['video:1', 'audio:1', 'caption:0'];
	await checkSelection(...group);
	await gates({ video: true, audio: true, caption: true });
	const before = await positions(), box = await key('video:1').boundingBox();
	const x = box.x + box.width * .65, y = box.y + box.height * .5;
	const rects = () => editor.locator('[data-key][aria-pressed=true]').evaluateAll(nodes =>
		Object.fromEntries(nodes.map(n => {
			const {x,y,width,height} = n.getBoundingClientRect();
			return [n.dataset.key,{x,y,width,height}];
		})));
	const beforeRects = await rects();
	assert.equal(await page.evaluate(([x,y]) => document.elementFromPoint(x,y)?.closest('[data-key]')?.dataset.key,[x,y]), 'video:1', 'pointer must start inside the leading selected clip');
	const gesture = await page.evaluateHandle(() => {
		const events = [];
		for (const type of ['pointerdown','dragstart','pointercancel','pointerup','drop'])
			document.addEventListener(type, e => events.push([type, e.target.closest('[data-key]')?.dataset.key]), { capture: true, once: true });
		return events;
	});
	await page.mouse.move(x, y);
	await page.mouse.down();
	await page.mouse.move(lane.x + 1, y, { steps: 15 });
	await page.mouse.up();
	const after = await positions(), delta = after['video:1'] - before['video:1'];
	assert(Math.abs(after['video:1'] - before['video:0']) < 1, 'mixed drag from inside clip must reach time zero: ' +
		JSON.stringify({down:[x,y],up:[lane.x+1,y],lane,before:beforeRects,after:await rects(),events:await gesture.jsonValue()}));
	await checkSelection(...group);
	for (const [id, left] of Object.entries(before))
		assert(Math.abs(after[id] - left - (group.includes(id) ? delta : 0)) < 1, 'incorrect drag displacement: ' + id);
	await button(editor, 'Undo').click();
	assert.deepEqual(await positions(), before, 'one Undo must restore the complete gesture');
	assert.deepEqual(unexpected, []);
	assert.deepEqual(errors, []);
	console.log('PASS Shift range, Ctrl toggle, selection gates, mixed pointer drag to zero, single native drag and Undo');
} finally {
	await browser?.close();
	await server?.close();
	if (staticServer) await new Promise(resolve => staticServer.close(resolve));
}
