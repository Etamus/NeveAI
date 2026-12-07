import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import sirv from 'sirv';
import {chromium} from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import {installMobileOfflineApi} from './fixtures/mobile-offline-api.mjs';

const mesh={id:'mesh-return',filename:'Mesh.glb',updated_at:5,meta:{content_type:'model/gltf-binary'}};
const glb=await readFile(process.env.NEVE_TEST_GLB ?? 'backend/data/cache/mesh_generation/smoke/neve-3d_00001_.glb');
const site=createServer(sirv('build',{single:true}));
await new Promise(resolve=>site.listen(0,'127.0.0.1',resolve));
const browser=await chromium.launch({args:['--use-angle=swiftshader','--enable-unsafe-swiftshader']});
try {
	const page=await browser.newPage({viewport:{width:1280,height:840}});
	await installMobileOfflineApi(page);
	let requests=0;
	await page.route('**/api/v1/files/mesh-return/content*',r=>{requests++;return r.fulfill({body:glb,contentType:'model/gltf-binary'});});
	await page.route('**/api/v1/files/generated?*',r=>r.fulfill({json:[mesh]}));
	await page.goto('http://127.0.0.1:'+site.address().port+'/library');
	const image=page.locator('.library-item[aria-label="Mesh.glb"] img');
	await image.waitFor();
	const original=await image.getAttribute('src');
	await page.locator('#sidebar-new-chat-button:visible').first().click();
	await image.waitFor({state:'detached'});
	await page.evaluate(()=>{
		window.firstMeshSource = null;
		const observer=new MutationObserver(()=>{
			const card=document.querySelector('.library-item[aria-label="Mesh.glb"]');
			if (card) {window.firstMeshSource=card.querySelector('img')?.getAttribute('src') ?? '';observer.disconnect();}
		});
		observer.observe(document.body,{childList:true,subtree:true});
	});
	await page.goBack();
	await image.waitFor();
	assert.equal(await page.evaluate(()=>window.firstMeshSource),original);
	assert.equal(requests,1);
	console.log('Return to library: image present on insertion, GLB fetched once');
} finally {await browser.close();site.closeAllConnections();site.close();}
