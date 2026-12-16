import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { chromium } from 'playwright';
import sirv from 'sirv';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', { single: true }));
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
let browser;
try {
	browser = await chromium.launch(process.env.TEST_BROWSER ? { executablePath: process.env.TEST_BROWSER } : {});
	const page = await browser.newPage({ viewport: { width: 1280, height: 800 }, locale: 'pt-BR' });
	page.setDefaultTimeout(8000);
	await installMobileOfflineApi(page);
	await page.addInitScript(() => localStorage.setItem('neveai.language', 'pt-BR'));
	const model = 'local/mobile-fixture';
	await page.route('**/api/config', (route) => route.fulfill({ json: {
		name: 'Neve AI', version: '3.7.52', default_models: model, file: { max_file_count: 10 },
		features: { auth: false, enable_websocket: false, enable_code_workbench: false, enable_haru_voice: false }
	} }));
	await page.route('**/api/version/updates', (route) => route.fulfill({ json: {
		current_tag: 'v3.7.52', latest_tag: 'v9.0.0', neve_update_available: true, update_available: true,
		llama_cpp: { current_tag: 'b1', latest_tag: 'b2', update_available: true }
	} }));
	const requests = [];
	await page.route('**/api/updater/**', (route) => {
		const action = new URL(route.request().url()).pathname.split('/').at(-1);
		if (action !== 'state') requests.push([action, route.request().postDataJSON()?.targets]);
		return route.fulfill({ json: { status: 'idle', mode: 'native-installer', installer_opened: action === 'download' } });
	});
	await page.goto(`http://127.0.0.1:${server.address().port}`);
	await page.getByRole('button', { name: 'Ditar' }).waitFor();
	assert.equal(await page.getByRole('button', { name: 'Modo de voz' }).count(), 0);
	await page.getByRole('button', { name: /Usu\u00e1rio|User menu/i }).click();
	await page.getByRole('menuitem').filter({ hasText: 'Configura\u00e7\u00f5es' }).click();
	await page.getByRole('tab', { name: 'Atualiza\u00e7\u00f5es' }).click();
	const panel = page.locator('#tab-updates');
	await panel.getByRole('button', { name: 'Abrir instalador', exact: true }).click();
	await page.getByText('Feche a Neve e confirme a atualiza\u00e7\u00e3o no instalador do macOS.').waitFor();
	assert.deepEqual(requests, [['download', ['neve', 'llama']]]);
	assert.equal(await panel.getByRole('button', { name: 'Reiniciar agora' }).count(), 0);
	assert.equal(await panel.getByRole('progressbar').count(), 0);
	console.log('macOS update handoff and dictation capability passed');
} finally {
	await browser?.close();
	await new Promise((resolve) => server.close(resolve));
}
