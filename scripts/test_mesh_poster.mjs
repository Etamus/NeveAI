import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { build } from 'vite';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';

const file = await readFile(process.env.NEVE_TEST_GLB ?? 'backend/data/cache/mesh_generation/smoke/neve-3d_00001_.glb');
assert.equal(file.toString('ascii', 0, 4), 'glTF');
const dir = await mkdtemp(join(tmpdir(), 'neve-mesh-poster-'));
let server, browser;
try {
	await build({ configFile: false, logLevel: 'error', publicDir: false, build: {
		outDir: dir, lib: {entry: 'src/lib/utils/meshPoster.ts', formats: ['es'], fileName: () => 'poster.js'}
	}});
	const serve = sirv(dir);
	server = createServer((req, res) => {
		if (req.url !== '/') return serve(req, res);
		res.setHeader('Content-Type', 'text/html');
		res.end('<!doctype html><img id="poster">');
	});
	await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
	const origin = 'http://127.0.0.1:' + server.address().port;
	browser = await chromium.launch({args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader']});
	for (const fallback of [false, true]) {
		const page = await browser.newPage({viewport: {width: fallback ? 390 : 1440, height: 900}});
		const errors = [], requests = [];
		page.on('pageerror', error => errors.push(error.message));
		await page.addInitScript(fallback => {
			localStorage.token = 'mesh-test-user';
			if (fallback) delete window.Worker;
			window.resources = {live: 0, peak: 0, opened: 0};
			function open() {
				resources.opened++;
				resources.peak = Math.max(resources.peak, ++resources.live);
			}
			if (!fallback) {
				window.Worker = class extends Worker {
					constructor(...args) { super(...args); open(); }
					terminate() { resources.live--; super.terminate(); }
				};
			} else {
				const get = HTMLCanvasElement.prototype.getContext;
				HTMLCanvasElement.prototype.getContext = function(type, ...args) {
					const context = get.call(this, type, ...args);
					if (type === 'webgl2' && context) {
						open();
						const ext = context.getExtension('WEBGL_lose_context');
						const lose = ext.loseContext.bind(ext);
						ext.loseContext = () => { resources.live--; lose(); };
					}
					return context;
				};
			}
		}, fallback);
		await page.route('**/api/v1/files/*/content', async route => {
			assert.equal(route.request().headers().authorization, 'Bearer mesh-test-user');
			requests.push(route.request().url().split('/').at(-2));
			await route.fulfill({body: file, contentType: 'model/gltf-binary'});
		});
		await page.goto(origin);
		const result = await page.evaluate(async () => {
			const {getMeshPoster} = await import('/poster.js');
			const url = id => '/api/v1/files/' + id + '/content';
			const cancel = new AbortController();
			const shared = getMeshPoster(url('a'));
			const same = getMeshPoster(url('a'), cancel.signal).catch(e => e.name);
			const skipped = getMeshPoster(url('skip'), cancel.signal).catch(e => e.name);
			const second = getMeshPoster(url('b'));
			cancel.abort();
			const [blob, another, sameStatus, queuedStatus] = await Promise.all([shared, second, same, skipped]);
			const bitmap = await createImageBitmap(blob);
			const canvas = document.createElement('canvas');
			canvas.width = bitmap.width; canvas.height = bitmap.height;
			const ctx = canvas.getContext('2d');
			ctx.drawImage(bitmap, 0, 0);
			bitmap.close();
			const {data} = ctx.getImageData(0, 0, canvas.width, canvas.height);
			let visible = 0, edges = 0;
			const colors = new Set();
			for (let i = 0; i < data.length; i += 4) {
				if (data[i+3] < 128) continue;
				visible++;
				const x = (i / 4) % canvas.width, y = Math.floor(i / 4 / canvas.width);
				if (!x || !y || x === canvas.width-1 || y === canvas.height-1) edges++;
				colors.add(data[i] << 16 | data[i+1] << 8 | data[i+2]);
			}
			const img = document.querySelector('#poster');
			img.src = URL.createObjectURL(blob);
			await img.decode();
			URL.revokeObjectURL(img.src);
			return {sameStatus, queuedStatus, width:canvas.width, height:canvas.height, visible, edges,
				colors:colors.size, bytes:blob.size, secondBytes:another.size, ...resources};
		});
		assert.deepEqual(requests, ['a','b']);
		assert.deepEqual([result.sameStatus, result.queuedStatus], ['AbortError','AbortError']);
		assert.deepEqual([result.opened, result.peak, result.live], [2, 1, 0]);
		assert.deepEqual([result.width,result.height,result.edges], [384,384,0]);
		assert(result.visible > 1000 && result.colors > 30 && result.secondBytes === result.bytes);
		await page.locator('#poster').screenshot();
		await page.reload();
		const hit = await page.evaluate(async () => {
			const {getMeshPoster} = await import('/poster.js');
			const blob = await getMeshPoster('/api/v1/files/a/content');
			return [blob.size, resources.opened];
		});
		assert.deepEqual(hit, [result.bytes, 0]);
		assert.deepEqual(requests, ['a','b']);
		let releaseRequest, markStarted;
		const hold = new Promise(resolve => {releaseRequest = resolve;});
		const started = new Promise(resolve => {markStarted = resolve;});
		await page.route('**/slow.glb', async route => {
			markStarted();
			await hold;
			await route.abort();
		}, {times:1});
		const aborted = page.evaluate(async () => {
			const {getMeshPoster} = await import('/poster.js');
			const controller = new AbortController();
			window.stopDownload = () => controller.abort();
			return getMeshPoster('/slow.glb', controller.signal).then(() => 'resolved', e => e.name);
		});
		await started;
		await page.evaluate(() => window.stopDownload());
		releaseRequest();
		assert.equal(await aborted, 'AbortError');
		let attempts = 0;
		await page.route('**/retry.glb', route => route.fulfill({
			body: ++attempts === 1 ? Buffer.from('invalid') : file, contentType:'model/gltf-binary'
		}));
		const retried = await page.evaluate(async () => {
			const {getMeshPoster} = await import('/poster.js');
			const failed = await getMeshPoster('/retry.glb').then(() => false, () => true);
			return [failed, (await getMeshPoster('/retry.glb')).size, resources.live];
		});
		assert.deepEqual(retried, [true, result.bytes, 0]);
		assert.deepEqual(errors, []);
		console.log('PASS', fallback ? 'mobile canvas' : 'desktop worker', result);
		await page.close();
	}
} finally {
	await browser?.close();
	server?.closeAllConnections();
	if (server?.listening) await new Promise(resolve => server.close(resolve));
	await rm(dir, {recursive:true, force:true});
}
