import assert from 'node:assert/strict';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', {single: true}));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch();
const folder='logs/composer-row-review';
await mkdir(folder,{recursive:true});
const reference=process.env.COMPOSER_REFERENCE==='1';
const generating=process.env.COMPOSER_GENERATING==='1';
try {
 for (const width of [1440, 1024, 390]) for(const ongoing of generating?[true]:[false,true]) {
  const name=width+'-'+(generating?'gerando':ongoing?'conversa':'novo');
  const page = await browser.newPage({viewport:{width,height:900}});
  await page.addInitScript(()=>{localStorage.setItem('neveai.language','pt-BR');localStorage.setItem('theme','dark');});
  await installMobileOfflineApi(page);
  await page.route('**/api/v1/chats/align',route=>route.fulfill({json:{id:'align',chat:{models:['local/mobile-fixture'],history:{currentId:'a',messages:{u:{id:'u',role:'user',content:'Olá',childrenIds:['a']},a:{id:'a',parentId:'u',childrenIds:[],role:'assistant',model:'local/mobile-fixture',content:'Olá!',done:!generating,...(generating?{usage:{context_window:8192,total_tokens:200,prompt_tokens:24,tokens_per_second:65}}:{})}}}}}}));
  if(generating)await page.route('**/api/tasks/chat/align',route=>route.fulfill({json:{task_ids:['active']}}));
  await page.goto((process.env.COMPOSER_ORIGIN || 'http://127.0.0.1:'+server.address().port)+(ongoing?'/c/align':''));
  const input = page.locator('#chat-input:visible');
  const surface = page.locator('#message-input-container:visible');
  const measure = () => surface.evaluate(el => {
   const box = el.getBoundingClientRect();
   return Object.fromEntries(['#input-menu-button','#thinking-dropdown-container > button','.composer-dictate-button','#send-message-button'].map(selector => {
    const b=el.querySelector(selector).getBoundingClientRect();
    return [selector, [b.x - box.x, box.bottom - b.bottom, b.y + b.height/2]];
   }));
  });
  await input.fill('Primeira linha');
  if(generating)await surface.getByRole('button',{name:/^Parar$|^Stop$/}).waitFor({timeout:5000});
  await page.evaluate(()=>document.fonts.ready);
  await page.waitForTimeout(200);
  const b=await surface.boundingBox();
  const clip={x:Math.max(0,Math.floor(b.x)-8),y:Math.max(0,Math.floor(b.y)-160),width:Math.min(width,Math.ceil(b.width)+16),height:Math.min(286,900-Math.max(0,Math.floor(b.y)-160))};
  const shot=state=>page.screenshot({path:folder+'/'+(reference?'antes-':'')+name+'-'+state+'.png',clip,caret:'hide'});
  const compact=await measure();
  if(reference) await writeFile(folder+'/'+name+'.json',JSON.stringify(compact));
  else if(process.env.CHECK_COMPACT)assert.deepEqual(compact,JSON.parse(await readFile(folder+'/'+name+'.json','utf8')));
  await shot('retraida');
  const watch=()=>surface.evaluate(el=>{
   const selectors=['#input-menu-button','#thinking-dropdown-container > button','.composer-dictate-button','#send-message-button'];
   const controls=selectors.map(s=>el.querySelector(s));
   const initial=controls.map(c=>c.getBoundingClientRect());
   let displacement=0,frame,remounted=false;
   const sample=()=>{
    controls.forEach((c,i)=>{
     if(el.querySelector(selectors[i])!==c)remounted=true;
     const r=c.getBoundingClientRect();
     displacement=Math.max(displacement,Math.abs(initial[i].x-r.x),Math.abs(initial[i].y-r.y));
    });
    frame=requestAnimationFrame(sample);
   };
   sample();
   window.stopRowWatch=()=>{cancelAnimationFrame(frame);return {displacement,remounted};};
  });
  await watch();
  await input.fill('Primeira linha\nSegunda linha');
  await page.waitForFunction(()=>document.querySelector('#message-input-container.flex-col'));
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const compare=async state=>{
   const expanded=await measure();
   await shot(state);
   if(reference)return;
   for(const selector of Object.keys(compact)){
    for(const i of [0,1,2])assert(Math.abs(compact[selector][i]-expanded[selector][i])<=1,JSON.stringify({width,ongoing,state,selector,i,compact,expanded}));
   }
  };
  await compare('multiline');
  const trace=await page.evaluate(()=>window.stopRowWatch());
  if(!reference)assert(!trace.remounted && trace.displacement<=1,JSON.stringify({name,trace}));
  await input.fill('');
  await input.fill('Primeira linha');
  await watch();
  await input.press('End');
  await page.keyboard.insertText(' Palavra longa'.repeat(10));
  await page.waitForFunction(()=>document.querySelector('#message-input-container.flex-col'));
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const wrappedTrace=await page.evaluate(()=>window.stopRowWatch());
  if(!reference)assert(!wrappedTrace.remounted && wrappedTrace.displacement<=1,JSON.stringify({name,wrappedTrace}));
  await input.fill('');
  await input.fill('Primeira linha');
  await surface.locator('#input-menu-button').click();
  await page.locator('.composer-integrations-menu button').filter({hasText:/Web Search|Busca na web/i}).first().click();
  await surface.locator('.message-input-active-controls button').first().waitFor();
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  await compare('integration');
  const chip=surface.locator('.message-input-active-controls button').first(),before=await chip.boundingBox();
  await input.fill('Primeira linha\nSegunda linha\nTerceira linha');
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const after=await chip.boundingBox();
  if(!reference)assert(Math.abs(before.x-after.x)<=1 && Math.abs(before.y-after.y)<=1,JSON.stringify({name,before,after}));
  console.log({name,trace});
  await page.close();
 }
} finally { await browser.close(); await new Promise(resolve=>server.close(resolve)); }
