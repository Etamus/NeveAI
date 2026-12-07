import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {readFile} from 'node:fs/promises';
import sirv from 'sirv';
import {chromium} from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import {installMobileOfflineApi} from './fixtures/mobile-offline-api.mjs';

const site=createServer(sirv('build',{single:true}));
await new Promise(resolve=>site.listen(0,'127.0.0.1',resolve));
const browser=await chromium.launch();
try {
	const page=await browser.newPage({viewport:{width:1440,height:900}});
	await installMobileOfflineApi(page);
	const model='local/mobile-fixture';
	const table='| City | Region |\n| --- | --- |\n| Kyoto | Kansai |';
	const content=['Before the table',table,'Between tables',table,'After the table'].join('\n\n');
	await page.route('**/api/v1/chats/tables',r=>r.fulfill({json:{id:'tables',chat:{models:[model],history:{currentId:'a',messages:{
		u:{id:'u',role:'user',content:'Compare',childrenIds:['a']},
		a:{id:'a',role:'assistant',model,parentId:'u',childrenIds:[],done:true,content}
	}}}}}));
	await page.goto('http://127.0.0.1:'+site.address().port+'/c/tables');
	const tables=page.locator('.markdown-table'), actions=page.locator('.table-actions');
	const shown=()=>actions.evaluateAll(nodes=>nodes.map(n=>getComputedStyle(n).opacity==='1'));
	await page.getByText('Between tables',{exact:true}).hover();
	assert.deepEqual(await shown(),[false,false]);
	await tables.first().hover();
	assert.deepEqual(await shown(),[true,false]);
	const csv=actions.first().getByRole('button',{name:/CSV/});
	await csv.hover();
	assert.deepEqual(await shown(),[true,false]);
	const download=page.waitForEvent('download');
	await csv.click();
	assert((await readFile(await (await download).path(),'utf8')).includes('"Kyoto","Kansai"'));
	await tables.last().hover();
	assert.deepEqual(await shown(),[false,true]);
	await page.getByText('After the table',{exact:true}).hover();
	assert.deepEqual(await shown(),[false,false]);
	await actions.first().getByRole('button',{name:/^(Copy|Copiar)$/}).focus();
	await page.keyboard.press('Tab');
	assert(await csv.evaluate(el=>document.activeElement===el));
	assert.deepEqual(await shown(),[true,false]);
	console.log('Table hover scoped to individual tables; CSV download verified');
} finally {await browser.close();site.closeAllConnections();site.close();}
