import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server=createServer(sirv('build',{single:true}));
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const browser=await chromium.launch();
try {
	for (const cpu of [true,false]) {
		const page=await browser.newPage({viewport:{width:1280,height:800}});
		page.setDefaultTimeout(5000);
		await installMobileOfflineApi(page);
		await page.addInitScript(()=>{for (const k of ['sidebar-folders','sidebar-pinned-chats','sidebar-chats']) localStorage.setItem(k+'-folder-state','true');});
		const chat=id=>({id,title:id,updated_at:1700000000,created_at:1700000000});
		await page.route('**/api/config',r=>r.fulfill({json:{name:'Neve',version:'3',features:{auth:false,enable_folders:true}}}));
		await page.route('**/api/v1/chats/?*',r=>r.fulfill({json:[chat('normal')]}));
		await page.route('**/api/v1/chats/pinned',r=>r.fulfill({json:[{...chat('pinned'),pinned:true}]}));
		await page.route('**/api/v1/folders/',r=>r.fulfill({json:[{id:'project',name:'Project',parent_id:null,is_expanded:true}]}));
		await page.route('**/api/v1/chats/folder/project/list?*',r=>r.fulfill({json:[chat('nested')]}));
		let release;
		const gate=new Promise(resolve=>release=resolve);
		await page.route('**/llamacpp/status',async r=>{await gate; await r.fulfill({json:{cpu_only_runtime:cpu,server_binary_exists:true}});});
		await page.goto('http://127.0.0.1:'+server.address().port,{waitUntil:'domcontentloaded'});
		for (const id of ['normal','pinned','nested']) {
			const row=page.locator('[data-sidebar-chat-row]').filter({has:page.locator('a[href="/c/'+id+'"]')});
			if(id==='nested' && !await row.count()) await page.locator('#folder-project-button button').first().click();
			await row.hover();
			const more=row.locator('button[aria-label="Chat Menu"]');
			await more.click();
			const menu=page.getByRole('menu').last();
			await menu.hover();
			await page.mouse.move(1100,680);
			assert(await menu.isVisible());
			await page.evaluate(() => window.dispatchEvent(new Event('blur')));
			await page.evaluate(() => window.dispatchEvent(new Event('focus')));
			assert(await menu.isVisible(), 'Menu lost after blur/focus: '+id);
			assert(await row.locator('a.selected').count(), 'Row lost selection: '+id);
			assert.equal(await row.locator('.sidebar-chat-actions').evaluate(el=>getComputedStyle(el).opacity),'1',id);
			assert(await more.isVisible());
			assert(await row.locator('button[aria-pressed]').first().isVisible());
			await page.keyboard.press('Escape');
			await page.waitForFunction(id=>getComputedStyle(document.querySelector('a[href="/c/'+id+'"]').closest('[data-sidebar-chat-row]').querySelector('.sidebar-chat-actions')).opacity==='0',id);
			await row.hover();
			await more.click();
			await menu.waitFor();
			await page.keyboard.press('Escape');
			await menu.waitFor({state:'hidden'});
			assert.equal(await row.locator('.sidebar-chat-actions').evaluate(el=>getComputedStyle(el).opacity),'1','Closed with pointer on '+id);
		}
		const folder=page.locator('#folder-project-button');
		await folder.hover();
		await folder.getByRole('button',{name:/More|Mais/}).click();
		await page.getByRole('menu').last().waitFor();
		await page.mouse.move(1100,680);
		await page.evaluate(()=>{window.dispatchEvent(new Event('blur'));window.dispatchEvent(new Event('focus'));});
		assert((await folder.getAttribute('class')).includes('selected'));
		assert(await folder.getByRole('button',{name:/More|Mais/}).isVisible());
		await page.keyboard.press('Escape');
		await page.locator('[id^="model-selector-"][id$="-button"]').first().click();
		const presets=page.locator('[data-model-selector-tools] button').last();
		await presets.click();
		assert.equal(await page.locator('[data-model-load-settings]').count(),0);
		await page.evaluate(()=>{
			window.bounds=[];
			function frame(){
				const menu=document.querySelector('[data-model-selector-content]');
				const panel=menu?.querySelector('[data-model-load-settings]');
				if(panel){const r=panel.getBoundingClientRect(); window.bounds.push([r.y,r.height,!!panel.querySelector('#load-setting-gpu-priority')]);}
				requestAnimationFrame(frame);
			}
			frame();
		});
		await page.waitForTimeout(225);
		release();
		await page.waitForFunction(()=>window.bounds.length>=12);
		const frames=await page.evaluate(()=>window.bounds);
		assert(frames.every(([y,h,gpu])=>y===frames[0][0] && h===frames[0][1] && gpu),JSON.stringify(frames));
		await presets.click();
		await presets.click();
		assert.equal(await page.locator('#load-setting-gpu-priority').isDisabled(),cpu);
		assert(await page.locator('#load-setting-engram').isDisabled());
		await page.close();
		console.log('PASS: project, pinned, normal menus; stable presets on '+(cpu?'CPU':'GPU'));
	}
} finally {await browser.close();server.closeAllConnections();server.close();}
