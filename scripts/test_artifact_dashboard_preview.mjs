import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { execFileSync } from 'node:child_process';
import sirv from 'sirv';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const { chromium } = await import('playwright').catch(error => {
	if (error.code !== 'ERR_MODULE_NOT_FOUND') throw error;
	return import('../logs/ui-image-26/node_modules/playwright/index.mjs');
});

// The installed frontend runs in isolation. A saved chat is read only on explicit opt-in.
const cases = [
	{ id: 'template', rows: '<?!= exampleRows ?>' },
	{ id: 'multiple', rows: '<?!= JSON.stringify(exampleRows) ?>',
		extra: 'const second = <?!= otherData ?>;\nconst literal = `\nconst x = <?!= keep ?>;\n`;\ndocument.body.dataset.literal = literal;' },
	{ id: 'literal', rows: '["<?!= exampleRows ?>"]' },
	{ id: 'unknown', rows: '<?!= include("serverFile") ?>', error: /Expected identifier but found "\?"/ },
	{ id: 'php', rows: '<?= $row ?>', error: /Expected identifier but found "\?"/ },
	{ id: 'syntax', rows: '1 + ;', error: /Unexpected/ },
	{ id: 'browser', rows: '[{"amount":7}]' },
	{ id: 'host', rows: '[{"amount":7}]', host: true, error: /google is not defined/i },
	{ id: 'template-host', rows: '<?!= serverData ?>', host:true, error: /google is not defined/i }
];

if (process.argv.includes('--saved-dashboard')) {
	const python = process.env.TEST_PYTHON || 'backend/neveai/venv/Scripts/python.exe';
	const code = `import sqlite3,json,sys
db=sqlite3.connect("file:backend/data/neve.db?mode=ro",uri=True)
row=db.execute("select chat from chat where title like ? order by updated_at desc limit 1",("%Melhore esse dash visualmente%",)).fetchone()
hist=json.loads(row[0])["history"]
msg=hist["messages"][hist["currentId"]]
assert msg["role"]=="assistant" and "<?!=" in msg["content"]
sys.stdout.buffer.write(msg["content"].encode("utf-8"))`;
	cases.push({ id: 'saved', content: execFileSync(python,['-c',code],{encoding:'utf8',maxBuffer:4*1024*1024}) });
}

function dashboard({ rows, host, extra = '' }) {
	return [
		'```html',
		`<!doctype html><html><body>
		<button id="toggle">Toggle</button><output id="metric"></output>
		<script>
			document.body.dataset.started = 'yes';
			const rows = ${rows};
			${extra}
			const amount = rows?.[0]?.amount ?? 0;
			const metric = document.querySelector('#metric');
			metric.textContent = String(amount);
			document.querySelector('#toggle').onclick = () => {
				metric.textContent = metric.textContent === '0' ? String(amount) : '0';
			};
			${host ? 'document.body.dataset.host = typeof google.script.run;' : ''}
		</script></body></html>`,
		'```'
	].join('\n');
}

const server = createServer(sirv(process.env.TEST_FRONTEND_DIR || 'backend/neveai/frontend', { single: true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const base = 'http://127.0.0.1:' + server.address().port;
let browser;
try {
	browser = await chromium.launch({ executablePath: process.env.TEST_BROWSER, chromiumSandbox: true });
	for (const test of cases) {
		const page = await browser.newPage({ serviceWorkers: 'block', acceptDownloads: false });
		page.setDefaultTimeout(6500);
		try {
			await page.route('**/*', route => new URL(route.request().url()).origin === base
				&& route.request().method() === 'GET' ? route.continue() : route.abort());
			await page.routeWebSocket('**/*', socket => socket.close());
			await installMobileOfflineApi(page);
			const model = 'local/mobile-fixture';
			const id = 'dashboard-' + test.id;
			const history = { currentId: 'a', messages: {
				u: { id: 'u', role: 'user', parentId: null, childrenIds: ['a'], content: 'Dashboard' },
				a: { id: 'a', role: 'assistant', parentId: 'u', childrenIds: [], model, done: true, content: test.content ?? dashboard(test) }
			} };
			await page.route(base + '/api/v1/chats/' + id, route =>
				route.fulfill({ json: { id, chat: { history, models: [model] } } }));
			await page.goto(base + '/c/' + id);
			await page.locator('[data-artifact-results] [data-artifact-open]').first().click();
			const viewer = page.locator('[data-artifact-preview]');
			const frame = viewer.frameLocator('iframe');
			const status = viewer.getByRole('status');
			if (test.error) {
				await status.waitFor();
				assert.match(await status.innerText(), test.error);
				assert.equal(await frame.locator('body').getAttribute('data-started'), test.host ? 'yes' : null);
			} else if (test.id === 'saved') {
				await frame.locator('button:visible,input:visible,select:visible').first().waitFor();
				assert.equal(await status.count(), 0);
			} else {
				const metric = frame.locator('#metric');
				const normal = test.id === 'browser';
				await metric.filter({ hasText: normal ? /^7$/ : /^0$/ }).waitFor();
				await frame.locator('#toggle').click();
				assert.equal(await metric.textContent(), '0');
				if (test.id === 'multiple') assert.match(await frame.locator('body').getAttribute('data-literal'), /<\?!= keep \?>/);
				assert.equal(await status.count(), 0);
			}
			assert.equal(await viewer.locator('[data-preview-placeholder]').count(), 0);
			if (test.id === 'template') {
				await page.locator('[data-artifact-menu]').click();
				await page.getByRole('menuitem', {name:/^(Code|Código)$/i}).click();
				await page.locator('.cm-line').filter({hasText:'<?!= exampleRows ?>'}).first().waitFor();
			}
			console.log('PASS dashboard preview:', test.id);
		} finally {
			await page.close();
		}
	}
} finally {
	await browser?.close();
	await new Promise(resolve => server.close(resolve));
}
