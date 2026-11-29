import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const files = Array.from({length:8}, (_,i)=>({id:'doc'+i,type:'file',name:'spreadsheet-'+i+'.xlsb',size:4500}));
files.push({type:'image',name:'sample.png',url:'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/AwoAAAAASUVORK5CYII='});
const model='local/mobile-fixture', history={currentId:'a',messages:{
	u:{id:'u',role:'user',content:'Edit attachments',files,parentId:null,childrenIds:['a']},
	a:{id:'a',role:'assistant',content:'Test',done:true,model,parentId:'u',childrenIds:[]}
}};
const server=createServer(sirv('backend/neveai/frontend',{single:true}));
await new Promise(r=>server.listen(0,'127.0.0.1',r));
const browser=await chromium.launch({executablePath:process.env.TEST_BROWSER});
try {
	for (const width of [1440,390]){
		const page=await browser.newPage({viewport:{width,height:900}});
		await installMobileOfflineApi(page);
		await page.route('**/api/v1/chats/edit-tiles',r=>r.fulfill({json:{id:'edit-tiles',chat:{history,models:[model]}}}));
		await page.goto('http://127.0.0.1:'+server.address().port+'/c/edit-tiles');
		const edit=page.locator('.edit-user-message-button').first(),strip=page.locator('[data-edit-attachments]');
		await edit.click();
		const tiles=strip.locator('.composer-file-tile'),image=strip.locator('.composer-image-thumbnail');
		assert.equal(await tiles.count(),8);
		const geometry=el=>({w:el.offsetWidth,h:el.offsetHeight});
		assert.deepEqual(await tiles.first().evaluate(geometry),await image.evaluate(geometry));
		assert.equal(await tiles.first().evaluate(el=>el.offsetWidth===el.offsetHeight && el.offsetWidth>40),true);
		if(width===390) assert(await strip.evaluate(el=>el.scrollWidth>el.clientWidth));
		const remove=tiles.first().locator('[data-attachment-remove]');
		await tiles.first().hover(); await remove.click();
		assert.equal(await tiles.count(),7);
		await page.locator('#close-edit-message-button').click();
		await edit.click();assert.equal(await tiles.count(),8);
		assert.equal(await strip.locator('[data-attachment-remove]').count(),9);
		await tiles.first().hover();await remove.click();
		await page.locator('#confirm-edit-message-button').click();
		await strip.waitFor({state:'hidden'});
		const sent=page.locator('.user-message:visible').last();
		await sent.getByText('spreadsheet-1.xlsb',{exact:true}).first().waitFor();
		assert.equal(await sent.getByText('spreadsheet-0.xlsb',{exact:true}).count(),0);
		await page.close(); console.log('PASS edit attachments',width);
	}
} finally { await browser.close(); server.close(); }
