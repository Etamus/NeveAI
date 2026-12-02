import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {readFile} from 'node:fs/promises';
import sirv from 'sirv';
import {chromium} from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import utils from '../logs/ui-image-26/node_modules/playwright-core/lib/utilsBundle.js';
import {installMobileOfflineApi} from './fixtures/mobile-offline-api.mjs';

const file = await readFile(process.env.NEVE_TEST_GLB ?? 'backend/data/cache/mesh_generation/smoke/neve-3d_00001_.glb');
const server = createServer(sirv('build',{single:true}));
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const browser = await chromium.launch({args:['--enable-webgl','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
try {
	for (const [width, fallback] of [[1440,false],[390,false],[1440,true]]) {
		const page = await browser.newPage({viewport:{width,height:width===390?844:900}});
		const errors = [];
		page.on('pageerror',e=>errors.push(e.message));
		await page.addInitScript(fallback=>{
			if (fallback) Object.defineProperty(HTMLCanvasElement.prototype,'transferControlToOffscreen',{value:undefined});
			const get=HTMLCanvasElement.prototype.getContext;
			window.webglCalls=0;
			HTMLCanvasElement.prototype.getContext=function(type,...args) {
				if(type.includes('webgl')) window.webglCalls++;
				return get.call(this,type,...args);
			};
		},fallback);
		await installMobileOfflineApi(page);
		let fetches=0;
		await page.route('**/api/v1/files/sample/content',r=>{fetches++;return r.fulfill({body:file,contentType:'model/gltf-binary'});});
		const model='local/mobile-fixture';
		await page.route('**/api/v1/chats/test-mesh',r=>r.fulfill({json:{id:'test-mesh',chat:{models:[model],history:{currentId:'a',messages:{
			u:{id:'u',role:'user',content:'Model',parentId:null,childrenIds:['a']},
			a:{id:'a',role:'assistant',parentId:'u',model,childrenIds:[],content:'',done:true,files:[{id:'sample',name:'Model.glb',type:'model3d'}]}
		}}}}}));
		await page.goto('http://127.0.0.1:'+server.address().port+'/c/test-mesh');
		const card=page.locator('[data-mesh-result]'), canvas=card.locator('canvas');
		await card.scrollIntoViewIfNeeded();
		const viewport=card.locator('[data-mesh-view]');
		await viewport.waitFor({timeout:60000});
		const before=await canvas.screenshot();
		const img=utils.PNG.sync.read(before), colors=new Set();
		for(let i=0;i<img.data.length;i+=64) colors.add(img.data.readUInt32BE(i));
		assert(colors.size>30,'Blank preview');
		const box=await canvas.boundingBox();
		await page.mouse.move(box.x+box.width*.4,box.y+box.height*.5);
		await page.mouse.down();await page.mouse.move(box.x+box.width*.6,box.y+box.height*.6,{steps:6});await page.mouse.up();
		assert(!(await canvas.screenshot()).equals(before),'Orbit unchanged');
		const rotated=await canvas.screenshot();
		await page.mouse.wheel(0,-300);
		assert(!(await canvas.screenshot()).equals(rotated),'Zoom unchanged');
		for (const index of [1,2,3,0]) {
			const previous=await canvas.screenshot();
			await viewport.click();
			await page.getByRole('menuitemradio').nth(index).click();
			assert(!(await canvas.screenshot()).equals(previous),'Display mode unchanged');
		}
		await card.evaluate(el=>{ const spacer=document.createElement('div'); spacer.style.height='300vh'; el.before(spacer); });
		const scroller=page.locator('#messages-container');
		await scroller.evaluate(el=>el.scrollTop=0);
		await canvas.waitFor({state:'detached'});
		await page.evaluate(()=>{
			window.reentryTasks=[];
			new PerformanceObserver(list=>window.reentryTasks.push(...list.getEntries().map(e=>Math.round(e.duration)))).observe({type:'longtask'});
		});
		await card.scrollIntoViewIfNeeded();
		await viewport.waitFor({timeout:60000});
		assert.equal(fetches,1,'Repeated download after returning');
		assert.equal(await page.evaluate(()=>window.webglCalls>0),fallback,'Unexpected render thread');
		assert.deepEqual(errors,[]);
		console.log('PASS',width,fallback?'fallback':'worker','file bytes',file.length,'main-thread long tasks at reentry (ms):',await page.evaluate(()=>window.reentryTasks));
		await page.close();
	}
} finally {await browser.close();server.closeAllConnections();server.close();}
