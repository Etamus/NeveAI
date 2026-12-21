import assert from 'node:assert/strict';
import { mkdtemp, mkdir, readFile, readdir, rm, stat, unlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { sveltekit } from '@sveltejs/kit/vite';
import { createServer } from 'vite';
const { chromium } = await import('playwright').catch(error => {
	if (error.code !== 'ERR_MODULE_NOT_FOUND') throw error;
	return import('../logs/ui-image-26/node_modules/playwright/index.mjs');
});

const stem = 'unsloth--Inkling-2-Mini-GGUF--c9c8ce97--Inkling-2-Mini-UD-IQ4_XS';
const label = 'Inkling-2-Mini-UD-IQ4_XS', id = 'local/' + stem, filename = stem + '.gguf';
const tmp = await mkdtemp(join(tmpdir(), 'neve-catalog-')), dir = join(tmp, 'models');
const saved = { id, name: 'Unsloth  Inkling 2 Mini Gguf  C9C8Ce97  Inkling 2 Mini Ud Iq4 Xs', meta: {}, params: {}, is_active: true };
let legacy = false, holdScan = false, scans = 0, probes = 0, loaded = false;
const waits = new Set(), held = new Set(), saves = [], loads = [], unloads = [];
const revision = async () => (await stat(dir, { bigint: true })).mtimeNs.toString();
const json = (res, data, status = 200) => {
	if (!res.destroyed) res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }).end(JSON.stringify(data));
};
const records = async () => (await readdir(dir)).map(filename => ({
	id: 'local/' + filename.slice(0, -5), filename, is_loaded: loaded, file_size: 32, file_size_human: '32 B'
}));
const body = async req => { let text = ''; for await (const chunk of req) text += chunk; return JSON.parse(text); };
const until = async (condition, message) => {
	const end = Date.now() + 10000;
	while (!await condition()) { assert.ok(Date.now() < end, message); await sleep(25); }
};
const fixture = {
	name: 'isolated-local-catalog', enforce: 'pre',
	async load(path) {
		if (path.endsWith('/src/routes/+layout.svelte')) return readFile(new URL('./fixtures/local-catalog-selector.svelte', import.meta.url), 'utf8');
	},
	configureServer(server) {
		server.middlewares.use(async (req, res, next) => {
			const { pathname, searchParams } = new URL(req.url, 'http://fixture');
			if (pathname === '/llamacpp/models/revision') {
				probes++;
				if (legacy) return json(res, {}, 404);
				const since = searchParams.get('since'), current = await revision();
				if (since !== current) return json(res, { revision: current });
				waits.add(res);
				const timer = setInterval(async () => {
					const changed = await revision();
					if (changed !== since) json(res, { revision: changed });
				}, 50);
				res.once('close', () => { clearInterval(timer); waits.delete(res); });
				return;
			}
			if (pathname === '/api/models') {
				const data = (await records()).map(row => ({ id: row.id, name: saved.name, owned_by: 'llamacpp', llamacpp: { filename: row.filename } }));
				if (searchParams.get('refresh') === 'true') {
					scans++;
					if (holdScan) { held.add(res); res.once('close', () => held.delete(res)); return; }
				}
				return json(res, { data });
			}
			if (pathname === '/api/v1/models/base') return json(res, [saved]);
			if (pathname === '/api/v1/models/model/update') {
				const payload = await body(req);
				saves.push(payload);
				Object.assign(saved, payload);
				return json(res, saved);
			}
			if (pathname === '/llamacpp/models/load') { loads.push(await body(req)); loaded = true; return json(res, { id, filename }); }
			if (pathname === '/llamacpp/models/unload') { unloads.push(await body(req)); loaded = false; return json(res, { id }); }
			if (pathname === '/llamacpp/models') return json(res, { models: await records() });
			if (pathname === '/llamacpp/media-state') return json(res, { epoch: 'fixture', revision: loads.length + unloads.length, busy: false, loaded_models: loaded ? await records() : [] });
			if (pathname === '/llamacpp/models/mmproj') return json(res, { mmproj_files: [] });
			if (pathname === '/llamacpp/status') return json(res, { server_binary_exists: true, automatic_context: true, gpu_priority_supported: true });
			if (pathname === '/llamacpp/vram') return json(res, { available: false });
			if (pathname.startsWith('/api/') || pathname.startsWith('/llamacpp/')) return json(res, []);
			next();
		});
	}
};

let server, browser;
try {
	await mkdir(dir);
	await writeFile(join(dir, filename), 'fixture');
	// No project build hooks, no backend proxy, and no writes to the shared build.
	server = await createServer({ configFile: false, plugins: [fixture, sveltekit()], cacheDir: join(tmp, 'vite'),
		define: { APP_VERSION: '"fixture"', APP_BUILD_HASH: '"fixture"', __NEVE_ARTIFACT_VERSION__: '"fixture"' },
		logLevel: 'error', server: { host: '127.0.0.1', port: 0, hmr: false,
			watch: { ignored: ['**/.desktop/**', '**/backend/**', '**/logs/**', '**/models/**', '**/build/**', '**/static/**', '**/llamacpp-server/**'] } } });
	await server.listen();
	const origin = 'http://127.0.0.1:' + server.httpServer.address().port;
	browser = await chromium.launch({executablePath:process.env.TEST_BROWSER});
	const page = await browser.newPage({ serviceWorkers: 'block' });
	const errors = [];
	page.on('pageerror', err => errors.push(err.message));
	await page.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
	await page.addInitScript(() => {
		// Deliver an old fetch's abort *after* the new opening already owns a refresh.
		const fetch = window.fetch;
		window.fetch = async (...args) => {
			try { return await fetch(...args); } catch (error) {
				if (window.delayCatalogAbort && String(args[0]).includes('/api/models?refresh=true')) {
					await new Promise(resolve => { window.releaseCatalogAbort = resolve; });
				}
				throw error;
			}
		};
	});
	await page.goto(origin + '/error', { waitUntil: 'domcontentloaded' });
	const trigger = page.locator('#model-selector-0-button'), list = page.locator('[data-model-selector-content]');
	const row = page.locator('[data-model-selector-row]');
	const verifyNameTooltip = async name => {
		const tip = page.locator('.tippy-box[data-state="visible"]').getByText(label, {exact:true});
		await name.hover();
		assert.deepEqual(await name.evaluate(node=>node._tippy.props.delay), [600,0]);
		await sleep(350);
		assert.equal(await tip.count(), 0);
		await tip.waitFor({timeout:2000});
		await page.mouse.move(1,1);
		await tip.waitFor({state:'hidden',timeout:2000});
	};
	const close = async () => { await page.keyboard.press('Escape'); await list.waitFor({ state: 'hidden' }); };
	await trigger.waitFor({ timeout: 120000 });
	assert.equal((await trigger.innerText()).trim(), label);
	assert.deepEqual([probes, scans], [0, 0]);

	await trigger.click();
	await until(() => waits.size === 1, 'selector did not long poll');
	assert.equal(await row.getAttribute('data-value'), id);
	assert.ok((await row.innerText()).includes(label));
	await verifyNameTooltip(row.getByText(label,{exact:true}));
	assert.equal(await list.getAttribute('aria-busy'), 'false');
	for (let n = 0; n < 2; n++) {
		const before = probes;
		json([...waits][0], { revision: await revision() }); // unchanged long-poll timeout
		await until(() => probes === before + 1 && waits.size === 1, 'heartbeat not renewed');
	}
	assert.equal(scans, 1);
	await unlink(join(dir, filename));
	await row.waitFor({ state: 'detached' });
	await until(async () => (await page.locator('#fixture-selection').textContent()) === '', 'removed last ID remains selected');
	assert.equal(scans, 2);
	await close();
	await until(() => !waits.size, 'closing did not disconnect the poll');
	const closed = [scans, probes];
	await writeFile(join(dir, filename), 'reinstalled fixture');
	await sleep(350);
	assert.deepEqual([scans, probes], closed);

	holdScan = true;
	await page.evaluate(() => { window.delayCatalogAbort = true; });
	await trigger.click();
	await until(() => held.size === 1, 'first refresh not held');
	await close();
	await until(() => !held.size, 'first list fetch not aborted');
	await trigger.click();
	await until(() => held.size === 1, 'second refresh not held');
	await page.waitForFunction(() => window.releaseCatalogAbort);
	await page.evaluate(() => { window.delayCatalogAbort = false; window.releaseCatalogAbort(); });
	assert.equal(await list.getAttribute('aria-busy'), 'true', 'stale finally cleared the new refresh');
	holdScan = false;
	json([...held][0], { data: [{ ...saved, owned_by: 'llamacpp', llamacpp: { filename } }] });
	await until(() => waits.size === 1, 'watch not resumed');
	assert.equal(await list.getAttribute('aria-busy'), 'false');
	await row.waitFor();
	await close();

	legacy = true;
	const beforeLegacy = [scans, probes];
	await trigger.click();
	await until(() => scans === beforeLegacy[0] + 1, 'legacy opening not refreshed');
	await sleep(5500);
	assert.deepEqual([scans, probes], beforeLegacy.map(n => n + 1), '404 retried while open');
	await close();
	await trigger.click();
	await until(() => scans === beforeLegacy[0] + 2, 'legacy reopen not refreshed');
	await close();

	await page.locator('#fixture-view').click();
	const edit = page.locator('[data-edit-model]'), field = page.locator('[data-model-editable-name]');
	const back = page.locator('[data-model-editor-header] [data-mobile-modal-close]');
	await verifyNameTooltip(page.locator('.unified-model-name').first());
	await edit.click();
	await field.focus();
	assert.equal(await field.inputValue(), label);
	assert.equal(await page.locator('[data-model-original-id]').inputValue(), label);
	assert.equal(await page.locator('[data-model-original-id]').getAttribute('title'), stem);
	await back.click();
	assert.equal(saves.length, 0, 'viewing a default must not write a model');
	await edit.click();
	await field.focus();
	await field.fill('My--edited--model');
	await back.click();
	await until(() => saves.length === 1, 'expected exactly one editor save');
	assert.equal(saves[0].id, id);
	assert.equal(saves[0].name, 'My--edited--model');
	await edit.waitFor();
	await page.getByRole('button', { name: 'Carregar', exact: true }).click();
	await until(() => loads.length === 1, 'missing load');
	assert.equal(loads[0].filename, filename);
	await page.locator('#fixture-view').click();
	await trigger.click();
	await row.getByText('My--edited--model', { exact: true }).waitFor();
	await row.hover();
	await row.locator('[data-model-selector-unload]').click();
	await until(() => unloads.length === 1, 'missing unload');
	assert.deepEqual(unloads[0], { model_id: id });
	await close();
	assert.equal(saves.length, 1, 'closing or unmounting the editor must not repeat the save');
	assert.deepEqual(errors, []);
	console.log('PASS: names, original IDs, editor save, load/unload, live unlink, idle heartbeats, close/abort race and single-refresh 404 fallback; no page errors.');
} finally {
	await browser?.close();
	await server?.close();
	await rm(tmp, { recursive: true, force: true });
}
