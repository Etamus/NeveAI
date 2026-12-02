import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import fs from 'node:fs/promises';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { createServer as tcpServer } from 'node:net';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import utils from '../logs/ui-image-26/node_modules/playwright-core/lib/utilsBundle.js';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv(process.env.SIDEBAR_SITE || 'build',{single:true}));
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
let browser, host;
let worst=0;
try {
	if(process.env.SIDEBAR_NATIVE) {
		const state=JSON.parse(await fs.readFile('.desktop/installed.json','utf8'));
		const socket=tcpServer();
		await new Promise(resolve=>socket.listen(0,'127.0.0.1',resolve));
		const port=socket.address().port;
		await new Promise(resolve=>socket.close(resolve));
		host=spawn(path.resolve('.desktop',state.host),['--root',process.cwd(),'--runtime',path.resolve('.desktop',state.runtime),'--profile',path.resolve('logs/sidebar-seam-profile'),'--url','http://127.0.0.1:'+server.address().port],{windowsHide:true,env:{...process.env,NEVE_WEBVIEW2_TEST_MODE:'1',NEVE_WEBVIEW2_DEBUG_PORT:String(port)}});
		for(let i=0;i<100&&!browser;i++) {
			try{browser=await chromium.connectOverCDP('http://127.0.0.1:'+port);}catch{await new Promise(r=>setTimeout(r,150));}
		}
		assert(browser,'Test WebView2 could not be started');
	} else browser=await chromium.launch({ignoreDefaultArgs:['--hide-scrollbars']});
	for (const [dpr,zoom,scale,height] of [[1,1,1,720],[1,1,1.15,813],[1.25,1,1.15,719],[1.25,.9,1.1,823],[1.5,1,1.25,719]]) {
		const page=host?browser.contexts()[0].pages()[0]:await browser.newPage({viewport:{width:1100,height},deviceScaleFactor:dpr});
		let session;
		if(host){
			session=await page.context().newCDPSession(page);
			await session.send('Emulation.setDeviceMetricsOverride',{width:1100,height,deviceScaleFactor:dpr,mobile:false});
		}
		await installMobileOfflineApi(page);
		const chats=Array.from({length:60},(_,i)=>({id:'seam-'+i,title:'Conversa de teste com bastante texto '+i,updated_at:1700000000-i}));
		await page.route('**/api/v1/chats/?*',r=>r.fulfill({json:chats}));
		await page.goto('http://127.0.0.1:'+server.address().port);
		const list=page.locator('.sidebar-scroll-fade');
		await list.locator('[href="/c/seam-59"]').waitFor({state:'attached'});
		for(const dark of [true,false]){
			let checkedInk=false;
			await page.evaluate(({dark,zoom,scale})=>{
				document.documentElement.classList.toggle('dark',dark);
				document.documentElement.style.zoom=String(zoom);
				document.documentElement.style.setProperty('--app-text-scale',String(scale));
			},{dark,zoom,scale});
			for(const [id,offset] of [[42,-2],[59,2]]) {
				const edge=await list.evaluate((el,[id,offset,zoom])=>{
					const title=el.querySelector('[href="/c/seam-'+id+'"] .sidebar-entry-title');
					const rect=title.getBoundingClientRect();
					const bottom=el.parentElement.getBoundingClientRect().bottom;
					el.scrollTop+=(rect.y+rect.height/2+offset-bottom)/zoom;
					if(!el.parentElement.querySelector('[data-test-edge]')) {
						const marker=document.createElement('div');
						marker.dataset.testEdge='';
						marker.style.cssText='position:absolute;left:2px;bottom:0;width:5px;height:4px;background:#19ff1a;z-index:5;pointer-events:none';
						el.parentElement.append(marker);
					}
					return {bottom};
				},[id,offset,zoom]);
				await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
				const shot=async()=>utils.PNG.sync.read(await page.screenshot());
				const actual=await shot();
				let boundary;
				for(let y=0;y<actual.height;y++)for(let x=0;x<18;x++){
					const i=4*(y*actual.width+x);
					if(actual.data[i]===25 && actual.data[i+1]===255 && actual.data[i+2]===26) boundary=y+1;
				}
				assert(boundary,'Missing painted edge reference');
				const hide=await page.addStyleTag({content:'.sidebar-entry-title {visibility:hidden !important}'});
				const reference=await shot();
				await hide.evaluate(el=>el.remove());
				let peak=0, hasInkAbove=false;
				for(let row=boundary-12;row<boundary+5;row++){
					const pos=(row+.5-boundary)/dpr;
					for(let col=35;col<175;col++){
						const i=4*(row*actual.width+col);
						const diff=Math.abs(actual.data[i]-reference.data[i]);
						if(pos < -3 && diff>2) hasInkAbove=true;
						if(pos >= -1.8) peak=Math.max(peak,diff);
					}
				}
				checkedInk ||= hasInkAbove;
				if(peak>2) console.log('Leak',dpr,zoom,scale,dark,id,edge.bottom,peak);
				worst=Math.max(worst,peak);
			}
			assert(checkedInk,'No title pixels detected above the footer');
		}
		await session?.detach();
		if(!host) await page.close();
	}
	assert(worst<=2,'Glyphs visible at list/footer seam: '+worst);
	console.log('PASS: physical-pixel comparisons across the list/footer seam; largest channel difference:',worst);
} finally {await browser?.close();host?.kill();server.closeAllConnections();server.close();}
