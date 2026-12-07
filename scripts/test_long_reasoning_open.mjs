import assert from 'node:assert/strict';
import { createServer, loadConfigFromFile } from 'vite';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const lines = Array.from({ length: 1000 }, (_, i) =>
	`Step ${i}: inspect **input** and compare \`values\` with A & B < C.`);
lines.unshift('[Fixture guide][guide]', '```js\nconst value = 42;\n```');
lines.push('[guide]: https://example.test/guide', 'Last searchable line.');
const plain = lines.join('\n\n');
const escaped = plain.split('\n').map(line => '&gt; ' + line.replaceAll('&', '&amp;').replaceAll('<', '&lt;')).join('\n');
const shortThought = '<details type="reasoning" done="true" duration="1">\n<summary>Thought</summary>\n&gt; **Short thought.**\n</details>';
const plainThought = '<details type="reasoning" done="true" duration="5">\n<summary>Thought</summary>\n' +
	'&gt; Plain prose with punctuation: 2 * 3 is 6.\n&gt;\n'.repeat(320) + '&gt; End.\n</details>';
const content = `<details type="reasoning" done="true" duration="5">\n<summary>Thought</summary>\n${escaped}\n</details>\n\n${shortThought}\n\n${plainThought}\n\n**Answer.**`;
const model = 'local/mobile-fixture';
const { config } = await loadConfigFromFile({ command: 'serve', mode: 'development' });
// The artifact bundler normally runs even on dev-server startup. Not needed here.
const server = await createServer({ ...config, configFile: false,
	plugins: config.plugins.filter(p => p.name !== 'neve-artifact-runtime'),
	server: { host: '127.0.0.1', port: 0, watch: {ignored:['**/*']} }, logLevel: 'error' });
let browser;
try {
	await server.listen();
	browser = await chromium.launch();
	for (const width of [1440, 390]) {
		const page = await browser.newPage({ viewport: {width, height: 900}, permissions: ['clipboard-read', 'clipboard-write'] });
		await installMobileOfflineApi(page);
		await page.route('**/api/v1/chats/long-thought', route => route.fulfill({json:{
			id:'long-thought', chat:{models:[model], history:{currentId:'answer', messages:{
				first:{id:'first', role:'user', content:'First question', parentId:null, childrenIds:['first-answer']},
				'first-answer':{id:'first-answer', role:'assistant', model, done:true, content:'First answer', parentId:'first', childrenIds:['user']},
				user:{id:'user', role:'user', content:'Test', parentId:'first-answer', childrenIds:['alternate','answer']},
				alternate:{id:'alternate', role:'assistant', model, done:true, content:'Alternate', parentId:'user', childrenIds:[]},
				answer:{id:'answer', role:'assistant', model, done:true, content, parentId:'user', childrenIds:[]}
			}}}
		}}));
		await page.goto(server.resolvedUrls.local[0] + 'c/long-thought', {timeout:120000, waitUntil:'domcontentloaded'});
		const panel = page.locator('#message-answer:visible .reasoning-minimal').first();
		const header = panel.locator('button.reasoning-header');
		await header.waitFor({timeout:120000});
		await header.scrollIntoViewIfNeeded();
		await page.evaluate(() => document.fonts.ready);
		const samples = [];
		for (let i = 0; i < 5; i++) {
			samples.push(await header.evaluate(async button => {
				const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
				await frame();
				const start = performance.now();
				button.click();
				await frame();
				const body = button.parentElement.querySelector('.reasoning-text');
				if (!body.textContent.includes('Last searchable line.') || !body.scrollHeight) throw Error('Incomplete mount');
				await frame();
				return Math.round(performance.now() - start);
			}));
			if (i < 4) {
				await header.click();
				await panel.locator('.flow-root').waitFor({state:'detached'});
			}
		}
		const median = [...samples].sort((a,b) => a-b)[2];
		console.log({width, characters:plain.length, clickToFrameMs:samples, median});
		if (!process.argv.includes('--measure-only')) {
			assert(median < 100, 'Opening missed the interactive latency budget');
			const body = panel.locator('.reasoning-text');
			const assertPlain = async (container, expected) => {
				const node = container.locator('[dir="auto"]');
				await node.waitFor();
				assert.equal(await node.textContent(), expected);
				assert.equal(await node.locator('*').count(), 0, 'Expected only a text node');
				assert.equal(await container.locator('button').count(), 0);
				assert(await node.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
			};
			await assertPlain(body, plain);
			await panel.locator('.grid').evaluate(el => Promise.all(el.getAnimations().map(a => a.finished)));
			const found = await body.evaluate(el => {
				getSelection().collapse(el, 0);
				const found = window.find('Last searchable line.', false, false, true);
				return {found:found && el.contains(getSelection().anchorNode), selection:getSelection().toString()};
			});
			assert(found.found && found.selection === 'Last searchable line.', JSON.stringify(found));
			const tailVisible = await body.evaluate(el => {
				el.scrollTop = el.scrollHeight;
				const box = el.getBoundingClientRect();
				const tail = getSelection().getRangeAt(0).getBoundingClientRect();
				return {top:tail.top-box.top, bottom:tail.bottom-box.top, height:box.height, scrollTop:el.scrollTop};
			});
			assert(tailVisible.scrollTop > 0 && tailVisible.top >= 0 && tailVisible.bottom <= tailVisible.height + 1, JSON.stringify(tailVisible));
			await body.evaluate(el => {
				const range = document.createRange();
				range.selectNodeContents(el.querySelector('.flow-root'));
				getSelection().removeAllRanges();
				getSelection().addRange(range);
			});
			await page.keyboard.press('Control+c');
			assert.equal((await page.evaluate(() => navigator.clipboard.readText())).replaceAll('\r\n','\n'), plain);
			await header.click();
			await panel.locator('.flow-root').waitFor({state:'detached'});
			await header.click();
			await assertPlain(body, plain);
			const message = page.locator('#message-answer:visible').first();
			const shortPanel = message.locator('.reasoning-minimal').nth(1);
			await shortPanel.locator('.reasoning-header').click();
			await assertPlain(shortPanel.locator('.reasoning-text'), '**Short thought.**');
			const plainPanel = message.locator('.reasoning-minimal').nth(2);
			await plainPanel.locator('.reasoning-header').click();
			await assertPlain(plainPanel.locator('.reasoning-text'), 'Plain prose with punctuation: 2 * 3 is 6.\n\n'.repeat(320) + 'End.');
			assert.equal(await message.locator('strong').innerText(), 'Answer.');

			for (const id of ['user','answer']) {
				const trigger = page.locator('#message-' + id + ':visible').getByRole('button', {name:/^(Delete|Excluir)$/i});
				await trigger.evaluate(async button => {
					button.click();
					await new Promise(requestAnimationFrame);
					const overlay = [...document.body.children].find(el => el.classList.contains('overscroll-contain') && el.querySelector('button'));
					if (!overlay) throw Error('Delete confirmation did not open');
					for (const el of [overlay, overlay.firstElementChild]) {
						if (el.getAnimations().some(a => a.effect.getTiming().duration > 0) || getComputedStyle(el).opacity !== '1')
							throw Error('Delete confirmation animated on entry');
					}
				});
				const cancel = page.getByRole('button', {name:/^(Cancel|Cancelar)$/i}).last();
				await cancel.click();
				await cancel.waitFor({state:'hidden'});
			}

			if (width === 1440) {
				let socket;
				await page.route('**/api/config', r => r.fulfill({json:{name:'Neve AI', default_models:model,
					features:{auth:false, enable_websocket:true}}}));
				await page.routeWebSocket('**/ws/socket.io/**', ws => {
					ws.send('0' + JSON.stringify({sid:'test', upgrades:[], pingInterval:60000, pingTimeout:20000, maxPayload:1000000}));
					ws.onMessage(data => { if (String(data).startsWith('40')) { socket = ws; ws.send('40{"sid":"fixture"}'); } });
				});
				const live = plainThought.replace('done="true"', 'done="false"');
				await page.route('**/api/v1/chats/live-thought', r => r.fulfill({json:{id:'live-thought',
					chat:{models:[model], history:{currentId:'answer', messages:{
						user:{id:'user', role:'user', content:'Test', parentId:null, childrenIds:['answer']},
						answer:{id:'answer', role:'assistant', model, done:false, content:live, parentId:'user', childrenIds:[]}
					}}}}}));
				await page.route('**/api/tasks/chat/live-thought', r => r.fulfill({json:{task_ids:['active']}}));
				await page.goto(server.resolvedUrls.local[0] + 'c/live-thought');
				await header.click();
				await body.getByText(/End\./).waitFor();
				const emit = data => socket.send('42' + JSON.stringify(['events', {
					chat_id:'live-thought', message_id:'answer', data:{type:'chat:completion', data}
				}]));
				const prefix = live.replace('\n</details>', '\n&gt; [New link](https://example.test/live)');
				let tail = '';
				for (let i = 0; i < 12; i++) {
					tail += ' chunk' + i;
					emit({content:prefix + tail + '\n</details>'});
					await page.waitForTimeout(60);
				}
				await body.getByText(/chunk11/).first().waitFor();
				assert((await body.textContent()).includes('[New link](https://example.test/live)'));
				assert.equal(await body.locator('button,a').count(), 0);
				const replacement = live.replace('End.', '**Replacement**');
				emit({content:replacement});
				await body.getByText(/\*\*Replacement\*\*/).waitFor();
				assert.equal(await body.locator('button,strong').count(), 0);
				emit({content:(prefix + tail + '\n</details>\n\nDone.').replace('done="false"', 'done="true"'), done:true});
				await panel.locator('.flow-root').waitFor({state:'detached'});
				await header.click();
				await body.getByText(/chunk11/).waitFor();
				assert.equal(await body.locator('button,a').count(), 0);
			}
		}
		await page.close();
	}
} finally {
	await browser?.close();
	await server.close();
}
