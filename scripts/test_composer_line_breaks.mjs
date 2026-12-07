import assert from 'node:assert/strict';
import { mkdir } from 'node:fs/promises';
import { createServer } from 'node:http';
import sirv from 'sirv';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const dir = 'logs/composer-breaks';
await mkdir(dir, {recursive:true});
const server = createServer(sirv('build', {single:true}));
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const browser = await chromium.launch({ignoreDefaultArgs:['--hide-scrollbars']});
try {
  for (const width of [1440, 390]) for (const ongoing of [false,true]) {
    const page = await browser.newPage({viewport:{width,height:900}});
    await installMobileOfflineApi(page);
    await page.route('**/api/v1/chats/breaks', r => r.fulfill({json:{id:'breaks',chat:{models:['local/mobile-fixture'],history:{currentId:'a',messages:{
      u:{id:'u',role:'user',content:'Teste',childrenIds:['a']},a:{id:'a',role:'assistant',content:'OK',done:true,parentId:'u',childrenIds:[],model:'local/mobile-fixture'}
    }}}}}));
    await page.goto('http://127.0.0.1:'+server.address().port+(ongoing?'/c/breaks':'/'));
    const input = page.locator('#chat-input:visible');
    await input.click();
    await page.evaluate(()=>document.fonts.ready);
    await page.waitForTimeout(200);
    const name = width+'-'+(ongoing?'chat':'novo');
    const suggestions = ()=>page.locator('[data-suggest-integration]:visible').first().evaluateAll(els=>els.flatMap(el=>[el,...el.children].map(n=>n.getBoundingClientRect().x)));
    const compact = await suggestions();
    const trace=[];
    for(let i=0;i<19;i++){
      await page.keyboard.press('Shift+Enter');
      trace.push(await input.evaluate(async el=>{
        const viewport = el.closest('#chat-input-container');
        const view = el.editor.view;
        const frames=[];
        for(let f=0;f<4;f++){
          await new Promise(requestAnimationFrame);
          frames.push(Math.round(view.coordsAtPos(view.state.selection.head).bottom));
        }
        return [frames,viewport.scrollTop,viewport.clientHeight,viewport.scrollHeight,view.state.selection.head];
      }));
      if(i===0){
        const expanded=await suggestions();
        console.log(name,'suggestions',compact,expanded);
        if(!ongoing && !process.env.BASELINE) {
          assert(compact.length > 0);
          assert.deepEqual(expanded,compact);
        }
      }
    }
    const overflow = trace.filter(([, , height, total])=>total>height);
    const positions = new Set(overflow.flatMap(([frames])=>frames));
    console.log(name,'caret Y during overflow:',[...positions]);
    if (!process.env.BASELINE) {
      assert(overflow.length>8);
      assert.equal(positions.size,1,'Caret moved after reaching maximum height');
      assert(trace.every((row,i)=>!i || row[4]>trace[i-1][4]),'Cursor did not advance in the document');
    }
    await page.screenshot({path:dir+'/'+(process.env.BASELINE?'before-':'after-')+name+'.png',caret:'initial'});
    await input.press('Control+Home');
    await page.keyboard.insertText('Inicio');
    assert(await input.evaluate(el=>{
      const {view}=el.editor, caret=view.coordsAtPos(view.state.selection.head);
      const box=el.closest('#chat-input-container').getBoundingClientRect();
      return el.textContent.startsWith('Inicio') && caret.top>=box.top-1 && caret.bottom<=box.bottom;
    }), 'Editing the first line must leave its caret visible');
    await input.press('Control+a');
    await input.press('Backspace');
    await page.locator('#message-input-container.flex-row').waitFor();
    if(!ongoing) assert.deepEqual(await suggestions(),compact);
    await page.close();
  }
} finally { await browser.close(); await new Promise(resolve=>server.close(resolve)); }
