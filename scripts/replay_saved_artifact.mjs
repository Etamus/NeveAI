// Local, opt-in A/B diagnostic. The original chat and generated code are never modified.
import { DatabaseSync } from 'node:sqlite';
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';
import sirv from 'sirv';

const ids = process.argv.slice(2);
if (!ids.length) throw Error('Pass the IDs of the saved chats to inspect');
const db = new DatabaseSync('backend/data/neve.db', {readOnly:true});
const server = createServer(sirv('backend/neveai/frontend', {single:true}));
await new Promise(resolve => server.listen(0,'127.0.0.1',resolve));
const base = 'http://127.0.0.1:' + server.address().port;
const browser = await chromium.launch({executablePath:process.env.TEST_BROWSER, args:['--enable-unsafe-swiftshader']});
try {
 for (const id of ids) {
  const fromFile = id.startsWith('--file=');
  const answers = fromFile ? [{id:'control',content:'```html\n'+await readFile(id.slice(7),'utf8')+'\n```'}]
    : Object.values(JSON.parse(db.prepare('SELECT chat FROM chat WHERE id = ?').get(id).chat).history.messages).filter(m=>m.role==='assistant');
  for (const {id:messageId,content} of answers) {
  const answer = content.replace(/<details\b[^>]*>[\s\S]*?<\/details>/gi,'');
  const html = [...answer.matchAll(/^```html[^\n]*\n([\s\S]*?)^```/gmi)].at(-1)?.[1];
  if (!html) continue;
  for (const mode of ['standalone','sidebar']) {
   const page = await browser.newPage({viewport:{width:1000,height:690}, serviceWorkers:'block'});
   const errors = new Set();
   page.on('pageerror', e=>errors.add(e.message.slice(0,260)));
   page.on('console',m=>{if(m.type()==='error') errors.add(m.text().slice(0,260))});
   page.on('response',r=>{if(r.status()>=400 && /\.js(?:\?|$)/.test(r.url())) errors.add(r.status()+' '+r.url())});
   await page.route('**/*',r=>{
    const u=new URL(r.request().url());
    if (u.origin===base || (r.request().method()==='GET' && u.protocol==='https:' && !u.search && (
        (/^(?:cdn\.jsdelivr\.net|unpkg\.com)$/.test(u.hostname) && /^\/(?:npm\/)?three@[\d.]+\/[\w./-]+\.js$/.test(u.pathname))
        || (u.hostname==='cdnjs.cloudflare.com' && /^\/ajax\/libs\/three\.js\/[\d.]+\/three\.module(?:\.min)?\.js$/.test(u.pathname))))) return r.continue();
    return r.abort();
   });
   await page.addInitScript(()=>{
    for(const proto of [window.WebGLRenderingContext?.prototype,window.WebGL2RenderingContext?.prototype]) {
     if(!proto) continue;
     for(const key of ['drawElements','drawArrays','drawElementsInstanced']) {
      const orig=proto[key]; if(!orig) continue;
      proto[key]=function(...args){window.__qaDraws=(window.__qaDraws||0)+1;return orig.apply(this,args)};
     }
    }
   });
   try {
    if(mode==='standalone'){
     await page.route(base+'/scene',r=>r.fulfill({contentType:'text/html',body:html}));
     await page.goto(base+'/scene',{waitUntil:'commit'});
    } else {
     await installMobileOfflineApi(page);
     const history={currentId:'a',messages:{
      u:{role:'user',id:'u',content:'Scene',parentId:null,childrenIds:['a']},
      a:{role:'assistant',id:'a',parentId:'u',childrenIds:[],done:true,model:'local/mobile-fixture',content:answer}
     }};
     await page.route('**/api/v1/chats/replay',r=>r.fulfill({json:{id:'replay',chat:{history,models:['local/mobile-fixture']}}}));
     await page.goto(base+'/c/replay');
     await page.locator('[data-artifact-open]').first().click();
    }
    let f;
    for(let t=0;t<70;t++){
     const el=mode==='sidebar' ? await page.$('[data-artifact-preview] iframe') : null;
     f=el ? await el.contentFrame() : mode==='standalone'?page.mainFrame():null;
     await el?.dispose();
     if(f && await f.evaluate(()=>Boolean(window.__qaDraws)).catch(()=>false)) break;
     await page.waitForTimeout(180);
    }
    const counts=()=>({canvases:document.querySelectorAll('canvas').length,draws:window.__qaDraws||0});
    const initial=await f?.evaluate(counts);
    if(initial?.draws) await page.waitForTimeout(1600);
    const result=await f?.evaluate(counts);
    const status=await page.locator('[data-artifact-preview] [role=status]').allTextContents();
    await page.screenshot({path:'logs/artifact-replay-'+messageId+'-'+mode+'.png',timeout:10000});
    console.log(JSON.stringify({id:id.slice(0,8),messageId:messageId.slice(0,8),mode,initial,result,status,errors:[...errors].slice(0,8)}));
   } finally {await page.close()}
  }
  }
 }
} finally {db.close();await browser.close();server.close()}
