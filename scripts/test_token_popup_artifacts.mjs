import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server = createServer(sirv('build', {single: true}));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch();
try {
  for (const width of [1920, 1120]) {
    const page = await browser.newPage({viewport:{width,height:900}});
    page.setDefaultTimeout(3000);
    await installMobileOfflineApi(page);
    const model = 'local/mobile-fixture';
    await page.route('**/api/v1/chats/meter', r => r.fulfill({json:{id:'meter',chat:{models:[model],history:{currentId:'a',messages:{
      u:{id:'u',role:'user',content:'HTML',childrenIds:['a']},
      a:{id:'a',role:'assistant',model,parentId:'u',childrenIds:[],done:true,files:[{id:'generated-file',name:'Relatório.pdf',type:'file',generated:true,content_type:'application/pdf'}],content:'```html\n<!doctype html><html><body>Hello</body></html>\n```',usage:{context_window:8192,total_tokens:200,prompt_tokens:20,tokens_per_second:60}}
    }}}}}));
    await page.goto('http://127.0.0.1:'+server.address().port+'/c/meter');
    await page.route('**/files/generated-file/content',r=>r.fulfill({body:'%PDF-1.4 sample',contentType:'application/pdf'}));
    const file = page.locator('.result').filter({hasText:'Relatório.pdf'});
    assert.equal(await file.locator('span.text-xs').textContent(),'PDF');
    assert.equal(await file.locator('.save').evaluate(el=>getComputedStyle(el).opacity),'0');
    await file.hover();
    const fileSave = page.waitForEvent('download');
    await file.locator('.save button').click();
    assert.equal((await fileSave).suggestedFilename(),'Relatório.pdf');
    const card = page.locator('[data-artifact-results] .result').first();
    assert.equal(await card.locator('.save').evaluate(el=>getComputedStyle(el).opacity),'0');
    await card.hover();
    assert.equal(await card.locator('.save').evaluate(el=>getComputedStyle(el).opacity),'1');
    await card.locator('[data-artifact-open]').click();
    await page.locator('#artifacts-container').waitFor();
    const panel = page.locator('#artifacts-container');
    const menu = panel.locator('[data-artifact-menu]');
    const selectImmediately = async (name, keyboard = false) => {
      const item = page.getByRole('menuitem', {name});
      await item.evaluate((el, keyboard) => {
        const content = el.closest('[role="menu"]');
        window.artifactSelectionState = null;
        el.addEventListener(keyboard ? 'keydown' : 'click', () => {
          window.artifactSelectionState = [content.isConnected, document.querySelector('[data-artifact-menu]').getAttribute('aria-expanded')];
        },{once:true});
      }, keyboard);
      if (keyboard) await item.press('Enter');
      else await item.click();
      const state = await page.evaluate(()=>window.artifactSelectionState);
      assert.deepEqual(state,[false,'false'],'menu must be closed before selection event returns');
    };
    const frame = panel.frameLocator('iframe');
    await frame.getByText('Hello',{exact:true}).waitFor();
    await page.waitForFunction(()=>getComputedStyle(document.querySelector('[data-artifact-preview] iframe')).opacity==='1');
    await page.waitForFunction(async () => {
      if (!(await indexedDB.databases()).some(db=>db.name==='neve-rendered-artifact-posters')) return false;
      const db=await new Promise(r=>{const req=indexedDB.open('neve-rendered-artifact-posters');req.onsuccess=()=>r(req.result);});
      try{return await new Promise(r=>{const req=db.transaction('images').objectStore('images').count();req.onsuccess=()=>r(req.result>0);});}finally{db.close();}
    });
    await menu.click();
    await page.getByRole('menuitem',{name:/Refresh|Atualizar/}).waitFor();
    assert.equal(await page.getByRole('menuitem',{name:/^(Preview|Visualização)$/}).count(),0);
    const viewport=await panel.locator('iframe').boundingBox();
    await page.mouse.click(viewport.x+viewport.width*.75,viewport.y+viewport.height*.6);
    await page.getByRole('menu').waitFor({state:'detached'});
    await menu.click();
    await selectImmediately(/^(Code|Código)$/);
    await panel.locator('.cm-content').fill('<html><head><title>Edited title</title></head><body>Edited preview</body></html>');
    await panel.getByRole('button',{name:/^(Copy|Copiar)$/}).waitFor();
    await menu.click();
    assert.equal(await page.getByRole('menuitem',{name:/^(Code|Código)$/}).count(),0);
    assert.equal(await page.getByRole('menuitem',{name:/Refresh|Atualizar/}).count(),0);
    await selectImmediately(/^(Preview|Visualização)$/,true);
    await frame.getByText('Edited preview',{exact:true}).waitFor();
    const oldFrame = await panel.locator('iframe').elementHandle();
    await menu.click();
    await selectImmediately(/Refresh|Atualizar/);
    await oldFrame.waitForElementState('hidden');
    await frame.getByText('Edited preview',{exact:true}).waitFor();
    const saved=page.waitForEvent('download');
    await panel.getByRole('button',{name:/^Download$|^Baixar$/i}).click();
    const download=await saved;
    assert.equal(download.suggestedFilename(),'artifact.html');
    assert.equal(await download.failure(),null);
    assert((await fs.readFile(await download.path(),'utf8')).includes('Edited preview'));
    await page.mouse.move(15,15);
    await page.waitForTimeout(250);
    await page.screenshot({path:'logs/artefatos-painel-'+width+'.png'});
    const meter=page.locator('[data-token-usage-trigger]:visible');
    await meter.click();
    const popup=page.locator('[data-token-usage-popup]');
    await popup.waitFor();
    await page.waitForTimeout(300);
    const [b,p,c,a]=await Promise.all([meter,popup,page.locator('#chat-pane'),page.locator('#artifacts-container')].map(el=>el.boundingBox()));
    const center=b.x+(b.width-p.width)/2;
    const target=Math.max(c.x+8, Math.min(center,c.x+c.width-20-p.width));
    assert(Math.abs(p.x-target)<1,JSON.stringify({width,center,target,p}));
    assert(p.x+p.width<=a.x,'Popup overlaps artifacts');
    console.log({width,center,actual:p.x,boundary:c.x+c.width});
    const handle=await page.locator('[data-pane-resizer-id="controls-resizer"]').boundingBox();
    await page.mouse.move(handle.x+handle.width/2,handle.y+120);
    await page.mouse.down();
    await page.mouse.move(handle.x-155,handle.y+120,{steps:8});
    await page.mouse.up();
    const [side,composer,art]=await Promise.all(['#sidebar','#message-input-container','#artifacts-container'].map(s=>page.locator(s+':visible').first().boundingBox()));
    const margins=[composer.x-side.x-side.width,art.x-composer.x-composer.width];
    assert(Math.abs(margins[0]-margins[1])<=2 && Math.min(...margins)>=20,JSON.stringify(margins));
    await page.close();
  }
} finally { await browser.close(); await new Promise(resolve=>server.close(resolve)); }
