import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { chromium } from 'playwright';
import { preview } from 'vite';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server=await preview({configFile:false,build:{outDir:'build'},preview:{host:'127.0.0.1',port:0}});
let browser;
try {
  const base=`http://127.0.0.1:${server.httpServer.address().port}`;
  browser=await chromium.launch(process.env.TEST_BROWSER ? {executablePath:process.env.TEST_BROWSER} : {channel:'msedge'});
  const source='<button id="calculate">Calculate</button><output id="result">0</output><script type="module" src="ui.js"></script>';
  const file={generated:true,source:'artifact-edit',id:'coding-result',name:'quote.html',type:'file',content_type:'text/html',
    coding_project:{entry:'quote.html',target:'quote.html',bundled:true,siblings:[
      {path:'ui.js',content:'import {rate} from "./rate.js"; document.querySelector("#calculate").onclick=()=>{document.querySelector("#result").textContent=rate+" credits";};'},
      {path:'rate.js',content:'export const rate=35;'}]}};
  const model='local/mobile-fixture';
  const history={currentId:'draft',messages:{
    user:{id:'user',role:'user',content:'Edit the quote',parentId:null,childrenIds:['draft'],timestamp:1700000000},
    draft:{id:'draft',role:'assistant',content:'File edited.',done:true,parentId:'user',childrenIds:[],model,files:[file],timestamp:1700000001}
  }};
  const context=await browser.newContext({acceptDownloads:true,viewport:{width:1280,height:800}});
  await context.route('**/*',r=>r.request().url().startsWith(base+'/') ? r.continue() : r.abort());
  const page=await context.newPage();
  await installMobileOfflineApi(page);
  await page.route('**/api/v1/chats/coding-download',r=>r.fulfill({json:{id:'coding-download',title:'Download revision',
    user_id:'mobile-fixture-user',chat:{history,models:[model],title:'Download revision'}}}));
  await page.route('**/api/v1/files/coding-result/content',r=>r.fulfill({body:source,contentType:'text/html; charset=utf-8'}));
  await page.goto(base+'/c/coding-download',{waitUntil:'domcontentloaded'});
  const card=page.locator('[data-artifact-open]').filter({hasText:'quote.html'});
  await card.hover({timeout:30000});
  const saved=page.waitForEvent('download',{timeout:30000});
  await page.getByRole('button',{name:/^(Download|Baixar): quote\.html$/}).click();
  const download=await saved;
  assert.equal(download.suggestedFilename(),'quote.html');
  const html=await readFile(await download.path(),'utf8');
  const exported=await context.newPage();
  await exported.route('**/revision-export.html',r=>r.fulfill({body:html,contentType:'text/html'}));
  await exported.goto(base+'/revision-export.html');
  await exported.locator('#calculate').click({timeout:15000});
  assert.equal(await exported.locator('#result').innerText(),'35 credits');
  console.log('PASS: download from revised artifact card packages both JavaScript modules and runs offline.');
} finally {
  await browser?.close();
  await new Promise(resolve=>server.httpServer.close(resolve));
}
