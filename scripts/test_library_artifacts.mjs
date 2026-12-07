import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createServer } from 'vite';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import utils from '../logs/ui-image-26/node_modules/playwright-core/lib/utilsBundle.js';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const source = { id: 'chat-reply', chat_id: 'chat', created_at: 1, updated_at: 2 };
const content = '<html><head><title>Counter</title></head><body><button onclick="this.textContent=42">Count</button><output></output><script>document.querySelector("output").textContent="Rendered counter"</script></body></html>';
const mesh = { id: 'old-mesh', filename: 'Legacy.GLB', created_at: 2 };
const audio = Array.from({ length: 50 }, (_, i) => ({
	id: 'audio-' + i, filename: 'Track ' + i, created_at: 100 - i, meta: { content_type: 'audio/mpeg' }
}));
let glb = process.env.NEVE_TEST_GLB ? await readFile(process.env.NEVE_TEST_GLB) : undefined;
async function syntheticGlb(page) {
	return Buffer.from(await page.evaluate(async () => {
		const { Mesh, MeshStandardMaterial, TorusKnotGeometry } = await import('/node_modules/three/build/three.module.js');
		const { GLTFExporter } = await import('/node_modules/three/examples/jsm/exporters/GLTFExporter.js');
		const model = new Mesh(new TorusKnotGeometry(1, .3, 48, 8), new MeshStandardMaterial({color: 0x3794b0}));
		const bytes = await new GLTFExporter().parseAsync(model, {binary: true});
		model.geometry.dispose(); model.material.dispose();
		return Array.from(new Uint8Array(bytes));
	}));
}
function gate() {
	let release;
	const pending = new Promise(resolve => { release = resolve; });
	return { pending, release };
}
async function backWithPendingLists(page) {
	await Promise.all([
		page.waitForRequest(req => req.url().endsWith('/files/artifact-sources')),
		page.waitForRequest(req => req.url().includes('/files/generated?')),
		page.goBack()
	]);
}
const cornerColors = ['#ed2439', '#28d04b', '#264cdd', '#dfb12c'];
const portrait = '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="300" viewBox="0 0 200 300">' +
	'<rect width="200" height="300" fill="#fff"/>' +
	cornerColors.map((color, i) => `<rect x="${i % 2 * 160}" y="${Math.floor(i / 2) * 260}" width="40" height="40" fill="${color}"/>`).join('') + '</svg>';
async function storeTestCapture(page, markup) {
	await page.evaluate(async ({ content, markup }) => {
		const { extractArtifactResults } = await import('/src/lib/utils/artifactResults.ts');
		const { storeRenderedPoster } = await import('/src/lib/utils/artifacts/poster.ts');
		const blob = markup ? new Blob([markup], {type: 'image/svg+xml'})
			: await new Promise(resolve => document.createElement('canvas').toBlob(resolve, 'image/png'));
		await storeRenderedPoster(extractArtifactResults(content, 'reply')[0], blob);
	}, { content, markup });
}
async function assertCoverPoster(slot) {
	const { width, height, data } = utils.PNG.sync.read(await slot.screenshot({path: `logs/library-cover-${slot.page().viewportSize().width}.png`}));
	const scale = Math.max(width / 200, height / 300);
	for (const [i, color] of cornerColors.entries()) {
		const rgb = parseInt(color.slice(1), 16);
		const x = (width - 200 * scale) / 2 + i % 2 * 160 * scale;
		const y = Math.floor(i / 2) * 260 * scale;
		let left = width, top = height, right = -1, bottom = -1;
		for (let n = 0; n < width * height; n++) {
			// The mobile navigation shadow lightly shades pixels along the left edge.
			if ([16, 8, 0].some((shift, c) => Math.abs(data[n * 4 + c] - ((rgb >>> shift) & 255)) > 30)) continue;
			left = Math.min(left, n % width); right = Math.max(right, n % width + 1);
			top = Math.min(top, Math.floor(n / width)); bottom = Math.max(bottom, Math.floor(n / width) + 1);
		}
		if (y >= height || x >= width || x + 40 * scale <= 0) {
			assert.equal(right, -1, 'offscreen source corners should be cropped, not squeezed into the card');
			continue;
		}
		for (const [actual, expected] of [[left, Math.max(0, x)], [top, y], [right, Math.min(width, x + 40 * scale)], [bottom, Math.min(height, y + 40 * scale)]]) {
			assert(Math.abs(actual - expected) <= 2, `corner ${i} letterboxed or stretched in ${width}x${height}: ${actual} != ${expected}`);
		}
	}
}
const server = await createServer({ cacheDir: 'node_modules/.vite-library-artifacts', logLevel: 'error',
	plugins: [{ name: 'offline-library', configResolved(config) { config.server.proxy = undefined; } }],
	server: { host: '127.0.0.1', port: 0, hmr: false, watch: { ignored: ['**/logs/**', '**/scripts/**', '**/docs/**'] } }
});
let browser;
try {
	await server.listen();
	browser = await chromium.launch({ args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] });
	for (const width of [1440, 390]) {
		const page = await browser.newPage({ viewport: { width, height: 800 } });
		page.on('pageerror', error => console.error('Browser error:', error.message));
		await page.addInitScript(() => {
			const original = window.setInterval;
			window.libraryTestTimers = new Map();
			window.setInterval = (callback, delay, ...args) => {
				const id = original(callback, delay, ...args);
				if (delay === 15000) window.libraryTestTimers.set(id, callback);
				return id;
			};
			const clear = window.clearInterval;
			window.clearInterval = id => { window.libraryTestTimers.delete(id); clear(id); };
		});
		page.setDefaultTimeout(30000);
		await installMobileOfflineApi(page);
		let manifests = 0, details = 0, meshes = 0;
		let manifestRows = [source], generatedRows = [...audio, mesh];
		let indexGate = gate(), filesGate;
		await page.route('**/api/v1/files/**', async route => {
			const { pathname, searchParams } = new URL(route.request().url());
			if (pathname.endsWith('/artifact-sources')) { manifests++; await indexGate?.pending; return route.fulfill({ json: manifestRows }); }
			if (pathname.endsWith('/artifact-sources/chat-reply')) { details++; return route.fulfill({ json: { content } }); }
			if (pathname.endsWith('/old-mesh/content')) { meshes++; return route.fulfill({ body: glb, contentType: 'model/gltf-binary' }); }
			assert(pathname.endsWith('/generated'), pathname);
			await filesGate?.pending;
			const items = searchParams.get('kind') === 'document' ? [mesh] : generatedRows;
			const start = Number(searchParams.get('skip'));
			return route.fulfill({ json: items.slice(start, start + Number(searchParams.get('limit'))) });
		});
		// Let Vite discover the chat dependencies before measuring a same-document round trip.
		await page.goto(server.resolvedUrls.local[0], { timeout: 120000 });
		await page.locator('#chat-input').waitFor();
		if (width === 390) await page.evaluate(async source => {
			const {openDB} = await import('/node_modules/idb/build/index.js');
			const db = await openDB('neve-library-artifacts-v1', 1, {upgrade: db => db.createObjectStore('index')});
			await db.put('index', {revision: source.updated_at, items: [{id: 'reply:html', name: 'Counter'}]},
				JSON.stringify([3, 'mobile-fixture-user', source.id]));
			db.close();
		}, source);
		await page.goto(server.resolvedUrls.local[0] + 'library', { timeout: 120000 });
		const button = name => page.getByRole('button', { name, exact: true });
		// The lazy-load assertion requires the artifact never to be temporarily the first row.
		try { await button('Track 0').waitFor(); } finally { indexGate.release(); }
		glb ??= await syntheticGlb(page);
		await button('Counter').waitFor();
		await page.waitForFunction(() => document.querySelector('.library-page main')?.getAttribute('aria-busy') === 'false');
		assert.equal(await button('Counter').locator('img').count(), 0, 'no poster outside viewport');
		if (width === 390) assert.equal(details, 0, 'an existing index must not refetch offscreen source text');
		await page.waitForTimeout(1100); // Beyond the focus/poll coalescing window.
		const beforePoll = manifests;
		await Promise.all([
			page.waitForResponse(response => response.url().includes('/files/generated?')),
			page.evaluate(() => window.libraryTestTimers.forEach(tick => tick()))
		]);
		assert.equal(manifests, beforePoll, 'legacy poll must not scan chat sources');
		await Promise.all([
			page.waitForResponse(response => response.url().endsWith('/files/artifact-sources')),
			page.evaluate(() => window.dispatchEvent(new Event('neve:files-changed')))
		]);
		await button(/Load more|Carregar mais/i).click();
		// Clicking the button scrolls the last row into view. Filter to verify the viewer and cache.
		const modelTab = page.locator('.library-toolbar nav').getByRole('button', {name:/^(Models|Modelos)$/i});
		await modelTab.click();
		const poster = button(mesh.filename).locator('img');
		await poster.waitFor().catch(async error => {
			console.error('Mesh diagnostics', { url: page.url(), meshes, details, tab: await page.locator('nav [aria-pressed="true"]').allTextContents(),
				items: await page.locator('.library-item').count() });
			throw error;
		});
		const colors = png => {
			const { data } = utils.PNG.sync.read(png), values = new Set();
			for (let i = 0; i < data.length; i += 64) values.add(data.readUInt32BE(i));
			return values.size;
		};
		assert(colors(await poster.screenshot()) > 20, 'nonblank mesh poster');
		const warmSource = await poster.getAttribute('src');
		const meshDownloads = meshes;
		await button(/^(Songs|Músicas)$/i).click();
		await poster.waitFor({state:'detached'});
		await modelTab.click();
		await poster.waitFor();
		assert.equal(await poster.getAttribute('src'),warmSource);
		assert.equal(meshes,meshDownloads);
		await button(mesh.filename).click();
		const canvas = page.locator('[data-mesh-result="old-mesh"] canvas');
		await page.waitForFunction(() => document.querySelector('[data-mesh-view]'));
		assert(colors(await canvas.screenshot()) > 20, 'nonblank 3D viewer');
		const box = await canvas.boundingBox();
		const before = await canvas.screenshot();
		await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
		await page.mouse.down(); await page.mouse.move(box.x + box.width * .7, box.y + box.height * .6, { steps: 8 }); await page.mouse.up();
		assert(!(await canvas.screenshot()).equals(before), 'interactive orbit');
		await page.locator('[data-window-close]').click();
		await button(/Artifacts|Artefatos/i).click();
		const card = button('Counter');
		await card.locator('img').waitFor();
		assert.equal(await card.locator('iframe').count(), 0);
		const staticSource = await card.locator('img').getAttribute('src');
		assert(staticSource.startsWith('data:image/svg+xml'));
		await card.click();
		const count = page.frameLocator('[data-artifact-preview] iframe').getByRole('button', { name: 'Count' });
		await count.waitFor();
		await page.waitForFunction(() => getComputedStyle(document.querySelector('[data-artifact-preview] iframe')).opacity === '1');
		await page.waitForFunction(old => {
			const src = document.querySelector('.library-item[aria-label="Counter"] img')?.src;
			return src?.startsWith('data:image/svg+xml') && src !== old;
		}, staticSource);
		const captured = await card.locator('img').getAttribute('src');
		assert.match(Buffer.from(captured.split(',')[1], 'base64').toString(), /<output[^>]*>Rendered counter<\/output>/);
		const bounds = await count.boundingBox();
		await page.mouse.click(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
		await page.frameLocator('[data-artifact-preview] iframe').getByRole('button', { name: '42' }).waitFor();
		await page.locator('[data-window-close]').click();
		const search = page.getByRole('textbox', { name: /Search library|Pesquisar na biblioteca/i });
		await search.fill('absent'); await card.waitFor({ state: 'detached' });
		await search.fill('Counter'); await card.locator('img').waitFor();
		assert.equal(await card.locator('img').getAttribute('src'), captured);
		await modelTab.click(); await card.waitFor({ state: 'detached' });
		await button(/Artifacts|Artefatos/i).click();
		assert.equal(await card.locator('img').getAttribute('src'), captured);

		// Prime a first page containing both kinds of poster, then leave the route entirely.
		generatedRows = [mesh, audio[0]];
		await search.fill('');
		await page.locator('.library-toolbar nav').getByRole('button', {name: /^(All|Tudo)$/i}).click();
		await poster.waitFor();
		const downloadsBeforeDeparture = meshes;
		const leaveLibrary = async () => {
			await page.evaluate(() => window.libraryDocument = document);
			if (await page.locator('.library-page header button').isVisible()) await page.locator('.library-page header button').click();
			await page.getByRole('link', {name: /^(New Chat|Novo chat)$/i}).first().click();
			await page.waitForURL(url => url.pathname === '/');
			await page.locator('.library-page').waitFor({state: 'detached'});
			assert.equal(await page.evaluate(() => window.libraryDocument === document), true, 'departure must be SPA navigation');
		};
		await leaveLibrary();
		// A capture can finish in chat while the library is unmounted. Both frames are SVG.
		await storeTestCapture(page, portrait);
		const newSource = 'data:image/svg+xml;base64,' + Buffer.from(portrait).toString('base64');
		indexGate = gate(); filesGate = gate();
		await page.evaluate(({ meshName, meshUrl, artifactUrl }) => {
			const probe = window.libraryReturn = { first: null, badFrame: null, paints: 0 };
			function sample(paint = false) {
				const main = document.querySelector('.library-page main');
				if (!main) return;
				const items = [...main.querySelectorAll('.library-item')];
				const img = label => items.find(el => el.getAttribute('aria-label') === label)?.querySelector('img');
				const mesh = img(meshName), artifact = img('Counter');
				const state = { labels: items.map(el => el.getAttribute('aria-label')), mesh: mesh?.src === meshUrl,
					captured: artifact?.src === artifactUrl, empty: !!main.querySelector('p') };
				probe.first ??= state;
				if (!state.mesh || !state.captured || state.empty || !state.labels.includes('Track 0')) probe.badFrame ??= state;
				if (paint && [mesh, artifact].some(el => !el?.complete || !el.naturalWidth)) probe.badFrame ??= 'poster not ready to paint';
			}
			const observer = new MutationObserver(() => sample());
			observer.observe(document.body, {childList: true, subtree: true, attributes: true, attributeFilter: ['src']});
			let raf = requestAnimationFrame(function frame() {
				if (document.querySelector('.library-page')) { sample(true); probe.paints++; }
				raf = requestAnimationFrame(frame);
			});
			window.stopLibraryProbe = () => { observer.disconnect(); cancelAnimationFrame(raf); };
		}, {meshName: mesh.filename, meshUrl: warmSource, artifactUrl: newSource});
		try {
			await backWithPendingLists(page);
			await page.waitForFunction(() => window.libraryReturn?.paints >= 3);
			const {first, badFrame} = await page.evaluate(() => window.libraryReturn);
			assert.deepEqual(first, {labels: ['Track 0', mesh.filename, 'Counter'], mesh: true, captured: true, empty: false});
			assert.equal(badFrame, null, 'no blank grid, icon, or stale SVG while responses are held');
			assert.equal(await page.locator('.library-page main').getAttribute('aria-busy'), 'true');
			await page.mouse.move(0, 0);
			await card.locator('img').evaluate(img => img.decode());
			await assertCoverPoster(card.locator('img').locator('..'));
			await page.evaluate(() => window.stopLibraryProbe());
			generatedRows = [audio[1]];
			filesGate.release();
			await button('Track 1').waitFor(); await poster.waitFor({state: 'detached'});
			assert.equal(await card.locator('img').getAttribute('src'), newSource, 'file refresh does not clear the cached index');
			manifestRows = [];
			indexGate.release();
			await card.waitFor({state: 'detached'});
			await page.waitForFunction(() => document.querySelector('.library-page main')?.getAttribute('aria-busy') === 'false');
		} finally { filesGate.release(); indexGate.release(); }

		// Changing accounts in the same runtime must not seed the next mount with either old list.
		manifestRows = [source];
		await page.evaluate(() => window.dispatchEvent(new Event('neve:files-changed')));
		await card.locator('img').waitFor();
		await storeTestCapture(page);
		await card.locator('img[src^="data:image/png"]').waitFor();
		const png = await card.locator('img').getAttribute('src');
		await search.fill('absent'); await card.waitFor({state: 'detached'});
		await search.fill('Counter'); await card.locator('img').waitFor();
		assert.equal(await card.locator('img').getAttribute('src'), png, 'new PNG survives a remount');
		await leaveLibrary();
		await page.evaluate(async () => {
			const { user } = await import('/src/lib/stores/index.ts');
			user.update(value => ({...value, id: 'second-library-fixture'}));
			window.previousAccountShown = false;
			new MutationObserver(() => {
				if (document.querySelector('.library-item')) window.previousAccountShown = true;
			}).observe(document.body, {childList: true, subtree: true});
		});
		manifestRows = []; generatedRows = [audio[2]];
		indexGate = gate(); filesGate = gate();
		try {
			await backWithPendingLists(page);
			await page.locator('.library-page main[aria-busy="true"]').waitFor();
			assert.equal(await page.evaluate(() => window.previousAccountShown), false);
			assert.equal(await page.locator('.library-item').count(), 0);
		} finally { indexGate.release(); filesGate.release(); }
		await button('Track 2').waitFor();
		assert.equal(details, 2, 'index and poster reuse parsed source; opening the viewer rechecks provenance once');
		assert.equal(meshes, downloadsBeforeDeparture, 'warm SPA return never downloads the GLB again');
		assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
		await page.close();
		console.log('Library SPA return, live SVG capture, poster geometry, GLB and owner isolation: passed at ' + width + 'px');
	}
} finally {
	await browser?.close();
	await server.close();
}
