import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server=createServer(sirv('build',{single:true}));
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const browser=await chromium.launch();
try {
	const page=await browser.newPage({viewport:{width:1400,height:900}});
	page.setDefaultTimeout(5000);
	await installMobileOfflineApi(page);
	await page.goto('http://127.0.0.1:'+server.address().port);
	await page.getByRole('button',{name:/User menu|Usuário/i}).click();
	await page.getByRole('menuitem').filter({hasText:/Settings|Configurações/}).click();
	await page.locator('[aria-controls="tab-data-controls"]').click();
	const chats=await page.locator('#tab-chats .mb-1').first().boundingBox();
	await page.locator('[aria-controls="tab-updates"]').click();
	const updates=await page.locator('#update-versions-heading').boundingBox();
	assert(Math.abs(chats.x-updates.x)<1 && Math.abs(chats.y-updates.y)<1,JSON.stringify({chats,updates}));
	console.log('Aligned headings:',chats.x,chats.y);
} finally { await browser.close();server.closeAllConnections();server.close(); }
