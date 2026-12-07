import assert from 'node:assert/strict';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const base = process.env.NEVE_TEST_ORIGIN ?? 'http://127.0.0.1:8080';
const model = 'local/mobile-fixture';
const history = { currentId: 'a', messages: {
	u: { id: 'u', role: 'user', content: 'Question', parentId: null, childrenIds: ['a'] },
	a: { id: 'a', model, role: 'assistant', parentId: 'u', childrenIds: [], done: true,
		content: '<details type="reasoning" done="true" duration="13">\n<summary>Reasoning</summary>\nThoughts\n</details>\n\n' + 'Answer.\n\n'.repeat(50),
		statusHistory: [
			{ action: 'web_search', description: 'Searching the web', done: false },
			{ action: 'web_search_queries_generated', queries: ['a', 'b'], done: true },
			{ action: 'web_search', description: 'Searched {{count}} sites', items: [{ title: 'site', link: 'https://example.test' }], done: true },
			{ action: 'sources_retrieved', count: 4, done: true }
		] }
} };
const chat = process.env.NEVE_LAYOUT_CHAT_ID
	? (await (await fetch(base + '/api/v1/chats/' + process.env.NEVE_LAYOUT_CHAT_ID)).json()).chat
	: { history, models: [model] };
const browser = await chromium.launch();
try {
	for (const width of [1440, 390]) {
		const page = await browser.newPage({ viewport: { width, height: 900 } });
		await installMobileOfflineApi(page);
		await page.route('**/api/tasks/chat/**', r => r.fulfill({ json: { task_ids: [] } }));
		await page.route('**/api/v1/chats/layout-check', r => r.fulfill({ json: { id: 'layout-check', title: 'Layout', user_id: 'mobile-fixture-user', chat } }));
		await page.goto(base + '/c/layout-check');
		const trigger = page.locator('button[aria-expanded]').filter({hasText: /4 fontes recuperadas|Retrieved 4 sources/i}).first();
		await trigger.waitFor();
		await page.evaluate(() => document.fonts.ready);
		await page.waitForTimeout(600);
		await page.locator('#messages-container').hover();
		await page.mouse.wheel(0, -10000);
		await trigger.scrollIntoViewIfNeeded();
		await page.waitForTimeout(180);
		assert(await trigger.evaluate(el => el.getBoundingClientRect().top >= 0 && el.getBoundingClientRect().bottom <= innerHeight));
		for (const opening of [true, false, true, false]) {
			const samples = await trigger.evaluate(async el => {
				const reasoning = el.closest('.markdown-prose').querySelector('.reasoning-header');
				const sample = () => [el.getBoundingClientRect().top, reasoning.getBoundingClientRect().top];
				const result = [sample()];
				el.click();
				const start = performance.now();
				do {
					await new Promise(requestAnimationFrame);
					result.push(sample());
				} while (performance.now() - start < 420);
				return result;
			});
			const gaps = samples.map(([a,b]) => b-a);
			if (process.env.NEVE_LAYOUT_TRACE) console.log(samples.map(row => row.map(Math.round).join('/')).join(' '));
			const range = Math.abs(gaps.at(-1)-gaps[0]);
			const steps = gaps.slice(1).map((v,i) => (v-gaps[i])*(opening ? 1 : -1));
			console.log(width, opening ? 'open' : 'close', 'distance', range, 'largest step', Math.max(...steps), 'reverse', Math.min(...steps));
			assert(range > 40);
			assert(Math.min(...steps) >= -1, 'reasoning must not bounce back');
			assert(Math.max(...steps) < range * 0.30, 'reasoning must move gradually');
			assert(Math.max(...samples.map(([top]) => Math.abs(top-samples[0][0]))) < 2, 'source header must stay anchored away from the bottom');
		}
		const reasoning = page.locator('.reasoning-header').first();
		await reasoning.click();
		await reasoning.waitFor();
		await trigger.focus();
		await page.keyboard.press('Enter');
		await page.waitForTimeout(60);
		await page.keyboard.press('Enter');
		await page.waitForTimeout(300);
		assert.equal(await trigger.getAttribute('aria-expanded'), 'false');
		assert.equal(await reasoning.getAttribute('aria-expanded'), 'true', 'opening sources must not change reasoning state');
		await page.close();
	}
} finally { await browser.close(); }
