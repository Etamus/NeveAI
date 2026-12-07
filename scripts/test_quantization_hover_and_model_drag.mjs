import assert from 'node:assert/strict';
import { createServer } from 'vite';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = await createServer({
	logLevel: 'error',
	define: { APP_VERSION: JSON.stringify('test') },
	plugins: [{ name: 'offline-test', configResolved(config) { config.server.proxy = undefined; } }],
	server: { host: '127.0.0.1', port: 0, watch: { ignored: ['**/logs/**'] } }
});
let browser;
try {
	await server.listen();
	const origin = 'http://127.0.0.1:' + server.httpServer.address().port;
	browser = await chromium.launch({ executablePath: process.env.NEVE_TEST_BROWSER });
	const page = await browser.newPage({ locale: 'pt-BR', viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' });
	page.on('pageerror', err => console.error(err.message));
	await page.routeWebSocket('**/ws/**', ws => ws.close());
	await page.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
	await installMobileOfflineApi(page);
	const models = ['mobile-fixture', 'second-fixture'].map(name => ({ id: 'local/' + name, name, owned_by: 'llamacpp', info: { meta: {} } }));
	await page.route(url => url.pathname === '/api/models', r => r.fulfill({ json: { data: models } }));
	let savedOrder;
	await page.route('**/configs/models', r => {
		if (r.request().method() === 'POST') savedOrder = r.request().postDataJSON().MODEL_ORDER_LIST;
		return r.fulfill({ json: {} });
	});
	const neve = 'NeveAI/Neve-Sense-2-20B-GGUF', hf = 'Team/Test-GGUF';
	await page.route('**/llamacpp/catalog', r => r.fulfill({ json: { models: [{ id: 'neve-sense', repo: neve, name: 'Neve Sense' }] } }));
	await page.route('**/llamacpp/huggingface/search?**', r => r.fulfill({ json: { models: [{ id: hf, downloads: 100, likes: 1 }], next_cursor: null } }));
	const filename = repo => repo.split('/')[1] + '-long-quantization-name'.repeat(5) + '-Q4_K_M.gguf';
	await page.route('**/llamacpp/huggingface/files?**', r => r.fulfill({ json: {
		models: [{ path: filename(new URL(r.request().url()).searchParams.get('repo')), size: 100 }], encoders: []
	} }));
	await page.addInitScript(() => { localStorage.locale = 'pt-BR'; localStorage.token = 'fixture'; });
	await page.goto(origin, { waitUntil: 'networkidle', timeout: 120000 });

	const trigger = page.locator('[id^="model-selector-"][id$="-button"]').first();
	await trigger.click();
	const rows = page.locator('[data-model-selector-row]');
	const second = rows.filter({ hasText: 'second-fixture' });
	await second.hover();
	const cursor = el => getComputedStyle(el).cursor;
	assert.equal(await second.evaluate(cursor), 'pointer');
	await page.mouse.down();
	assert.equal(await second.evaluate(cursor), 'pointer');
	await page.mouse.up();
	await rows.first().waitFor({ state: 'hidden' });
	assert.match(await trigger.innerText(), /second-fixture/);
	await trigger.click();
	const first = rows.first();
	const initialOrder = await rows.evaluateAll(els => els.map(el => el.dataset.value));
	assert.equal(initialOrder.length, 2);
	const target = await rows.nth(1).boundingBox();
	await first.hover();
	await page.mouse.down();
	const originBox = await first.boundingBox();
	await page.mouse.move(originBox.x + originBox.width / 2 + 2, originBox.y + originBox.height / 2 + 1);
	await page.waitForFunction(() => getComputedStyle(document.querySelector('[data-model-selector-row]')).cursor === 'grabbing');
	await page.mouse.move(target.x + target.width / 2, target.y + target.height - 4, { steps: 12 });
	await page.waitForFunction(id => document.querySelector('[data-model-selector-row]').dataset.value !== id, initialOrder[0]);
	const saved = page.waitForResponse(r => r.url().endsWith('/configs/models') && r.request().method() === 'POST');
	await page.mouse.up();
	await saved;
	assert.deepEqual(savedOrder, initialOrder.reverse());
	assert.equal(await first.evaluate(cursor), 'pointer');
	assert.equal(await second.getAttribute('aria-selected'), 'true');
	await page.keyboard.press('Escape');
	console.log('OK: quick click selects; hold changes cursor; drag saves order without changing selection');

	await page.getByRole('button', { name: /^Modelos$/ }).first().click();
	await page.getByRole('button', { name: /^Baixar modelos$/i }).click();
	for (const [card, repo] of [['[data-catalog-model]', neve], ['[data-hf-repo]', hf]]) {
		await page.locator(card).first().getByRole('button').click();
		const name = page.locator('[data-hf-file]').getByText(filename(repo), { exact: true });
		assert(await name.evaluate(el => el.scrollWidth > el.clientWidth));
		const tip = page.getByRole('tooltip').getByText(filename(repo), { exact: true });
		await name.hover();
		await page.waitForTimeout(400);
		assert.equal(await tip.isVisible(), false);
		await tip.waitFor({ timeout: 1000 });
		await page.mouse.move(1, 1);
		await tip.waitFor({ state: 'hidden' });
		await page.locator('[data-hf-model-header] button').first().click();
		console.log('OK: delayed full quantization name for ' + repo);
	}
} finally {
	await browser?.close();
	await server.close();
}
