import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const base = process.env.ARTIFACT_BASE ?? 'http://127.0.0.1:8080';
const content = '```tsx App.tsx\nimport React,{useState} from "react";import {Label} from "./Label";import styles from "./style.module.css";export default function App(){const [count,setCount]=useState(0);return <main className={styles.page}><Label/><button id="built-count" onClick={()=>setCount(count+1)}>Count {count}</button></main>}\n```\n```tsx Label.tsx\nexport function Label(){return <h1>Production TSX</h1>}\n```\n```css style.module.css\n.page h1{color:rgb(12,110,80)}\n```';
const results = [];
const browser = await chromium.launch({executablePath:process.env.TEST_BROWSER});
try {
	for (const width of [1440, 390]) {
		const page = await browser.newPage({ viewport: { width, height: 900 } });
		const errors = []; page.on('pageerror', error => errors.push(error.message));
		await installMobileOfflineApi(page);
		await page.route('**/api/config', route => route.fulfill({ json: {
			name: 'Neve AI', version: '3.0.20', default_models: 'local/mobile-fixture',
			features: { auth: false, enable_websocket: false, enable_stable_diffusion: true, enable_code_execution: true },
			file: { max_file_count: 10 }
		} }));
		const history = { currentId: 'production-reply', messages: {
			'production-user': { id: 'production-user', role: 'user', content: 'Create a page', parentId: null, childrenIds: ['production-reply'], timestamp: 1700000000 },
			'production-reply': { id: 'production-reply', role: 'assistant', content, done: true, parentId: 'production-user', childrenIds: [], model: 'local/mobile-fixture', timestamp: 1700000001 }
		} };
		await page.route('**/api/v1/chats/built-artifact', route => route.fulfill({ json: { id: 'built-artifact', title: 'Production test', user_id: 'mobile-fixture-user', chat: { history, models: ['local/mobile-fixture'], title: 'Production test' } } }));
		await page.route('**/api/tasks/**', route => route.fulfill({ json: { task_ids: [] } }));
		const workerRequests = [];
		page.on('request', request => { if (/esbuild.*wasm|artifact-compiler.*\.js/.test(request.url())) workerRequests.push(request.url()); });
		await page.goto(base + '/c/built-artifact', { waitUntil: 'networkidle', timeout: 90000 });
		const resultsCard = page.locator('[data-artifact-results]');
		await resultsCard.waitFor();
		assert.equal(await resultsCard.getByText(/^(Pré-visualização|Artifact preview)$/).count(), 0);
		const codePreview = page.getByRole('button', { name: /^(Pré-visualização|Artifact preview)$/, exact: true }).first();
		await codePreview.waitFor({ timeout: 30000 });
		assert.equal(await page.locator('[data-artifact-preview]').count(), 0);
		assert.equal(workerRequests.length, 0, 'Compiler must not load before an explicit preview');
		await resultsCard.locator('[data-artifact-open]').first().hover();
		const download = page.waitForEvent('download');
		await resultsCard.getByRole('button', { name: /^(Baixar|Download):/ }).first().click();
		assert.match((await download).suggestedFilename(), /\.html$/);
		assert.equal(await page.locator('[data-artifact-preview]').count(), 0);
		await resultsCard.locator('[data-artifact-open]').first().click();
		await page.mouse.move(1, 1);
		assert.equal(await resultsCard.locator('.save').first().evaluate(el => getComputedStyle(el).opacity), '0',
			'Click focus must not keep the download control visible after the pointer leaves');
		const frame = page.frameLocator('[data-artifact-preview] iframe');
		await frame.locator('#built-count').waitFor({ timeout: 45000 });
		await frame.locator('#built-count').click();
		assert.equal(await frame.locator('#built-count').innerText(), 'Count 1');
		assert.equal(await frame.locator('h1').innerText(), 'Production TSX');
		assert.equal(await frame.locator('h1').evaluate(node => getComputedStyle(node).color), 'rgb(12, 110, 80)');
		const toolbar = page.locator('#artifacts-container');
		const expand = toolbar.getByRole('button', { name: /^(Expandir|Expand)$/ });
		await expand.hover();
		await toolbar.locator('.tippy-content').filter({hasText:/^(Expandir|Expand)$/}).waitFor();
		await expand.click();
		await page.waitForFunction(() => document.fullscreenElement?.id === 'artifacts-container');
		assert.equal(await toolbar.getByRole('button', {name: /^(Restaurar|Restore view)$/}).locator('svg path').getAttribute('d'), 'M5 14H10V19M19 10H14V5');
		for (const label of [/^(Baixar|Download)$/, /^(Restaurar|Restore view)$/, /^(Fechar|Close)$/]) {
			await toolbar.getByRole('button', { name: label }).hover();
			await toolbar.locator('.tippy-content').filter({ hasText: label }).waitFor();
		}
		assert.equal(await frame.locator('#built-count').innerText(), 'Count 1', 'Changing dimensions must not remount the iframe');
		await toolbar.getByRole('button', { name: /^(Restaurar|Restore view)$/ }).click();
		await page.waitForFunction(() => !document.fullscreenElement);
		assert.equal(await frame.locator('#built-count').innerText(), 'Count 1');
		await page.screenshot({ path: `logs/artifacts-built-${width}.png` });
		await toolbar.getByRole('button', { name: /^(Expandir|Expand)$/ }).click();
		await page.waitForFunction(() => document.fullscreenElement?.id === 'artifacts-container');
		await toolbar.getByRole('button', { name: /^(Fechar|Close)$/ }).click();
		await toolbar.waitFor({state:'hidden'});
		await page.waitForFunction(() => !document.fullscreenElement);
		await page.reload({ waitUntil: 'networkidle' });
		await codePreview.click();
		await frame.locator('#built-count').waitFor();
		assert.deepEqual(errors, []);
		results.push({ width, production_preview: true, multi_file_tsx: true, errors, compiler_requests: workerRequests.length });
		await page.goto(base, { waitUntil: 'networkidle', timeout: 90000 });
		await page.locator('.composer-more-trigger').click();
		await page.getByRole('button', { name: /Criar imagem|Create image/ }).click();
		await page.locator('#image-quality-dropdown-container > button').click();
		const image28 = page.getByRole('menuitemradio', { name: 'Neve Image 2.6', exact: true });
		assert.equal((await image28.innerText()).trim(), 'Neve Image 2.6', 'The model option must have no extra subtitle');
		await page.close();
	}
	await fs.writeFile('logs/artifacts-built-results.json', JSON.stringify(results, null, 2));
	console.log('PASS', results);
} finally { await browser.close(); }
