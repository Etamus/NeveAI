import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', { single: true }));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch({ args:['--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream'] });
try {
	for (const width of [1440,390]) {
		const page = await browser.newPage({ viewport:{width,height:900}, permissions:['microphone'] });
		await installMobileOfflineApi(page);
		const model = 'local/mobile-fixture';
		await page.route('**/api/v1/chats/meter', r => r.fulfill({json:{id:'meter',chat:{models:[model],history:{currentId:'a',messages:{
			u:{id:'u',role:'user',content:'Question',childrenIds:['a']},
			a:{id:'a',role:'assistant',model,parentId:'u',childrenIds:[],done:true,content:'Answer.',usage:{context_window:8192,total_tokens:200,prompt_tokens:20,tokens_per_second:60}}
		}}}}}));
		await page.goto('http://127.0.0.1:'+server.address().port+'/c/meter');
		const meter=page.locator('[data-token-usage-trigger]:visible'), popup=page.locator('[data-token-usage-popup]');
		const dictate=page.locator('.composer-dictate-button:visible'), form=page.locator('#message-input-container:visible');
		for (const expanded of [false,true]) {
			if (expanded) await page.locator('#chat-input').fill('First line\nSecond line\nThird line');
			await meter.waitFor();
			assert.deepEqual(await meter.evaluate(el => el.parentElement._tippy.props.delay),[150,0]);
			await meter.hover();
			await page.getByRole('tooltip').filter({hasText:await meter.getAttribute('aria-label')}).waitFor();
			assert.equal(await popup.count(),0);
			assert.equal(await meter.evaluate(el=>getComputedStyle(el).backgroundColor),'rgba(0, 0, 0, 0)');
			await page.waitForFunction(()=>getComputedStyle(document.querySelector('[data-token-usage-trigger] svg')).filter==='brightness(1.1)');
			await meter.click();
			await popup.waitFor();
			await page.waitForTimeout(220);
			assert.equal(await meter.evaluate(el => Boolean(el.closest('.message-input-actions-secondary'))),expanded);
			const [reason,indicator,mic,composer,card]=await Promise.all([page.locator('#thinking-dropdown-container:visible > button'),meter,dictate,form,popup].map(el=>el.boundingBox()));
			const left=indicator.x-(reason.x+reason.width),right=mic.x-(indicator.x+indicator.width);
			const send = await page.locator('#send-message-button:visible').boundingBox();
			const last = send.x-(mic.x+mic.width);
			assert(left > 0 && Math.abs(right-left)<0.1 && Math.abs(last-(left+3))<0.1,JSON.stringify({width,expanded,left,right,last}));
			const ring=await meter.locator('circle').first().boundingBox();
			assert(Math.abs(indicator.width-indicator.height)<0.1,'round hit area');
			assert(Math.abs(ring.x+ring.width/2-indicator.x-indicator.width/2)<0.1,'horizontal ring center');
			assert(Math.abs(ring.y+ring.height/2-indicator.y-indicator.height/2)<0.1,'vertical ring center');
			const gap=composer.y-(card.y+card.height);
			assert(gap>=3 && gap<=5,'composer gap: '+gap);
			for (const btn of expanded ? [dictate] : [dictate,page.locator('#send-message-button:visible')]) {
				await btn.hover();
				const label=await btn.getAttribute('aria-label');
				const tip=page.getByRole('tooltip').filter({hasText:label});
				await tip.waitFor();
				assert(await tip.evaluate(el=>Number(getComputedStyle(el.closest('[data-tippy-root]')).zIndex)>Number(getComputedStyle(document.querySelector('[data-token-usage-popup]')).zIndex)));
			}
			await dictate.click();
			const panel=page.locator('[data-composer-dictation]');
			await panel.waitFor();
			assert.equal(await page.locator('[data-token-usage-trigger]').count(),0);
			await popup.waitFor({state:'detached'});
			await panel.getByRole('button',{name:/Cancel|Cancelar/}).click();
			await meter.waitFor();
			assert.equal(await meter.getAttribute('aria-expanded'),'false');
			console.log('PASS',width,expanded?'expanded':'compact','gaps:',left,right,'popup:',gap);
		}
		await page.goto('http://127.0.0.1:'+server.address().port+'/');
		for (const expanded of [false,true]) {
			if (expanded) await page.locator('#chat-input').fill('First line\nSecond line\nThird line');
			await dictate.waitFor();
			assert.equal(await meter.count(),0);
			const [reason,mic,action]=await Promise.all([page.locator('#thinking-dropdown-container:visible > button'),dictate,page.locator('#send-message-button:visible')].map(el=>el.boundingBox()));
			const left=mic.x-reason.x-reason.width, right=action.x-mic.x-mic.width;
			assert(left>0 && Math.abs(right-left)<0.1,JSON.stringify({width,expanded,left,right}));
			console.log('PASS new chat',width,expanded?'expanded':'compact','gaps:',left,right);
		}
		await page.close();
	}
} finally { await browser.close(); server.close(); }
