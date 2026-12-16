import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { preview } from 'vite';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const server=await preview({configFile:false,build:{outDir:'build'},preview:{host:'127.0.0.1',port:0}});
let browser;
try {
  const base=`http://127.0.0.1:${server.httpServer.address().port}`;
  browser=await chromium.launch(process.env.TEST_BROWSER?{executablePath:process.env.TEST_BROWSER}:{channel:'msedge'});
  const page=await browser.newPage({viewport:{width:1360,height:860}});
  await page.addInitScript(()=>{
    localStorage.setItem('theme','dark');
    localStorage.setItem('neveai.language','pt-BR');
    localStorage.setItem('llamacpp_prioritize_gpu','true');
    window.downloadEvents={};
    const Native=window.EventSource;
    window.EventSource=class {
      constructor(url) {
        if(!url.includes('/llamacpp/download/status/')) return new Native(url);
        window.downloadEvents[url.split('/').at(-1)]=this;
      }
      close() {}
    };
  });
  await installMobileOfflineApi(page);
  const model='local/mobile-fixture';
  const chat={id:'menu-download',title:'Chat menu test',user_id:'mobile-fixture-user',chat:{title:'Chat menu test',models:[model],
    history:{currentId:'u',messages:{u:{id:'u',role:'user',content:'Test message',parentId:null,childrenIds:[],timestamp:1700000000}}}}};
  await page.route('**/api/v1/chats/menu-download',r=>r.fulfill({json:chat}));
  await page.route('**/api/tasks/**',r=>r.fulfill({json:{task_ids:[]}}));
  const first={task_id:'first',model_id:'neve-test',name:'Fixture',main_filename:'Fixture.gguf',status:'downloading',progress:.42,downloaded:42,total:100};
  let active=first, paused=null;
  await page.route('**/llamacpp/download/active',r=>r.fulfill({json:{task:active}}));
  await page.route('**/llamacpp/download/paused',r=>r.fulfill({json:{tasks:paused?[paused]:[]}}));
  await page.route('**/llamacpp/download/pause/*',async r=>{
    await new Promise(resolve=>setTimeout(resolve,160));
    paused={...active,status:'paused'};active=null;
    return r.fulfill({json:{task:paused}});
  });
  await page.route('**/llamacpp/download',r=>{
    active={...first,task_id:'resumed',status:'queued',progress:0};paused=null;
    return r.fulfill({json:{task_id:active.task_id}});
  });
  await page.route('**/llamacpp/download/cancel/*',r=>{
    const stopped={...(paused??active),status:'cancelled'};paused=active=null;
    return r.fulfill({json:{task:stopped}});
  });
  await page.goto(base+'/c/menu-download');
  const trigger=page.locator('#chat-context-menu-button');
  await trigger.waitFor({timeout:30000});
  await page.mouse.move(2,2);
  const bg=el=>getComputedStyle(el).backgroundColor;
  const idle=await trigger.evaluate(bg);
  await trigger.hover();
  await page.waitForFunction(idle=>getComputedStyle(document.querySelector('#chat-context-menu-button')).backgroundColor!==idle,idle);
  await trigger.click();
  await page.locator('[data-neve-chat-more-menu][data-state="open"]').waitFor();
  await page.mouse.move(2,2);
  await page.waitForTimeout(250);
  assert.notEqual(await trigger.evaluate(bg),idle,'open trigger should keep the hover fill');
  await page.keyboard.press('Escape');
  await page.waitForFunction(idle=>getComputedStyle(document.querySelector('#chat-context-menu-button')).backgroundColor===idle,idle);

  await page.locator('#model-selector-0-button').click();
  await page.getByRole('button',{name:'Predefinições',exact:true}).click();
  const presets=page.locator('[data-model-load-settings]');
  await presets.waitFor();
  assert.equal(await presets.locator('#load-setting-gpu-priority').count(),0);
  assert.equal(await presets.locator('#load-setting-workbench-label').innerText(),'Interpretação de código');
  await presets.locator('#load-setting-workbench-label').hover();
  await page.getByText('Coordena a revisão e a edição de códigos nas tarefas de programação.',{exact:true}).waitFor();
  await page.keyboard.press('Escape');

  async function assertSameControls(toggle, cancel, before) {
    for (const [i, locator] of [toggle,cancel].entries()) {
      const handle=await locator.elementHandle();
      assert(await handle.evaluate((element, original)=>original===element && getComputedStyle(element).opacity==='1',before[i]));
      const after=await handle.boundingBox();
      for(const key of ['x','y','width','height']) assert(Math.abs(after[key]-before[i+2][key])<1,`${key} shifted during download control transition`);
    }
  }
  const points=async(toggle,cancel)=>[await toggle.elementHandle(),await cancel.elementHandle(),await toggle.boundingBox(),await cancel.boundingBox()];

  const toast=page.locator('[data-model-download-toast]');
  const percentage=()=>toast.locator('[data-toast-progress-label] span').last().innerText();
  await toast.waitFor();
  assert.equal(await percentage(),'42%');
  const toastToggle=toast.locator('[data-toast-pause-download]'),toastCancel=toast.locator('[data-toast-cancel-download]');
  const toastBefore=await points(toastToggle,toastCancel);
  await toastToggle.click();
  await page.waitForFunction(()=>document.querySelector('[data-toast-pause-download]')?.getAttribute('aria-disabled')==='true');
  await assertSameControls(toastToggle,toastCancel,toastBefore);
  await toast.getByText(/^(Paused|Pausado)$/).waitFor();
  await assertSameControls(toastToggle,toastCancel,toastBefore);
  assert.equal(await percentage(),'42%');
  await toast.getByRole('button',{name:/^(Resume|Retomar)$/}).click();
  await page.waitForFunction(()=>!!window.downloadEvents.resumed);
  await assertSameControls(toastToggle,toastCancel,toastBefore);
  assert.equal(await percentage(),'42%','queued/resolving should not render zero on resume');
  const emit=state=>page.evaluate(event=>window.downloadEvents.resumed.onmessage({data:JSON.stringify(event)}),state);
  await emit({...first,task_id:'resumed',status:'resolving',progress:0});
  assert.equal(await percentage(),'42%');
  active={...first,task_id:'resumed',progress:.66,downloaded:66};
  await emit(active);
  await toast.getByText('66%',{exact:true}).waitFor();
  await toast.locator('[data-toast-pause-download]').click();
  await toast.getByText(/^(Paused|Pausado)$/).waitFor();
  await toast.locator('[data-toast-cancel-download]').click();
  await toast.waitFor({state:'hidden'});

  active=first;
  await page.reload();
  await page.getByRole('button',{name:/^(Models|Modelos)$/}).filter({visible:true}).first().click();
  await page.getByRole('button',{name:/^(Download models|Baixar modelos)$/}).filter({visible:true}).first().click();
  await page.locator('[data-model-download-hub]:visible [aria-label="Progresso do download"]').click();
  const menu=page.locator('[data-download-progress-menu]');
  const menuToggle=menu.locator('[data-pause-download], [data-resume-download]'),menuCancel=menu.locator('[data-cancel-download]');
  const menuBefore=await points(menuToggle,menuCancel);
  await menuToggle.click();
  await page.waitForFunction(()=>document.querySelector('[data-pause-download]')?.getAttribute('aria-disabled')==='true');
  await assertSameControls(menuToggle,menuCancel,menuBefore);
  await menu.getByText(/^(Paused|Pausado)$/).waitFor();
  await assertSameControls(menuToggle,menuCancel,menuBefore);
  await menuToggle.click();
  await page.waitForFunction(()=>!!window.downloadEvents.resumed);
  await assertSameControls(menuToggle,menuCancel,menuBefore);
  assert.equal(await menu.getByText('42%',{exact:true}).count(),1);
  await menuCancel.click();
  await menu.waitFor({state:'hidden'});
  console.log('Verified stable download controls in the toast and modal, chat-menu hover, and updated presets.');
} finally {
  await browser?.close();
  await new Promise(resolve=>server.httpServer.close(resolve));
}
