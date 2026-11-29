import fs from 'node:fs/promises';
import assert from 'node:assert/strict';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const origin = process.env.NEVE_TEST_ORIGIN ?? 'http://127.0.0.1:8080';
const output = 'logs/video-settings-dropdown';
const trigger = '#video-resolution-dropdown-container > button';
const panel = '#video-settings-panel';
let browser;
const results=[];
try {
 await fs.mkdir(output,{recursive:true});
 browser=await chromium.launch({executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH});
 for(const [name,viewport] of [['desktop',{width:1440,height:1000}],['mobile',{width:390,height:844}]]){
  const context=await browser.newContext({viewport,serviceWorkers:'block'});
  const page=await context.newPage();
  const errors=[];
  page.on('pageerror',error=>{errors.push(error.message);console.log('PAGEERROR',error.stack);});
  await page.routeWebSocket('**/*',ws=>ws.close());
  await page.route('**/*',route=>{
   const url=new URL(route.request().url());
   if(url.origin===origin&&!/^\/(api|llamacpp|ws|dbg|openai|audio|retrieval|health|static)(\/|$)/.test(url.pathname)) return route.continue();
   return route.fulfill({status:503,body:'Blocked by video settings fixture'});
  });
  await installMobileOfflineApi(page);
  await page.addInitScript(()=>{
   localStorage.setItem('neveai.videoResolution','672p');
   localStorage.setItem('neveai.videoDuration','8s');
  });
  async function boot(){
   await page.goto(origin,{waitUntil:'networkidle',timeout:90000});
   const more=page.locator('#input-menu-button'), chip=page.locator('[data-video-integration]');
   await more.waitFor();
   if(!await chip.isVisible()){
    await more.click();
    await page.locator('.composer-integrations-menu').getByText(/^(Criar vídeo|Create video)$/i).click();
   }
   await chip.waitFor({state:'visible'});
  }
  await boot();
  assert.equal(await page.locator('#video-duration-dropdown-container').count(),0);
  if(name==='mobile'){
   for(const model of ['Neve Video']){
    assert.equal(await page.locator(trigger).count(),0);
    assert.deepEqual(await page.evaluate(()=>[localStorage.getItem('neveai.videoResolution'),localStorage.getItem('neveai.videoDuration')]),['672p','8s']);
    for(const theme of ['dark','light']){
     await page.evaluate(theme=>document.documentElement.classList.toggle('dark',theme==='dark'),theme);
     await page.screenshot({path:`${output}/${name}-${theme}-${model.endsWith('1.5')?'vdn':'original'}.png`});
    }
   }
   await page.setViewportSize({width:1440,height:1000});
   await page.locator(trigger).waitFor({state:'visible'});
   assert.match(await page.locator(trigger).innerText(),/672p\s*•\s*8s/);
   await page.locator(trigger).click();
   await page.locator(panel).waitFor({state:'visible'});
   await page.setViewportSize(viewport);
   await page.locator(trigger).waitFor({state:'detached'});
   assert.equal(await page.locator(panel).count(),0,'Resizing must remove a portaled desktop panel');
   await boot();
   assert.equal(await page.locator(trigger).count(),0);
   assert.deepEqual(errors,[]);
   results.push({name,mobileDefaults:true,desktopPreferencesPreserved:true,resizeAndReload:true});
   await context.close();
   continue;
  }
  const chevron=await page.locator(trigger+' svg').evaluate(el=>({viewBox:el.getAttribute('viewBox'),path:el.querySelector('path').getAttribute('d'),width:el.getBoundingClientRect().width,height:el.getBoundingClientRect().height}));
  const modelChevron=await page.locator('#video-aspect-ratio-dropdown-container > button > svg').evaluate(el=>({viewBox:el.getAttribute('viewBox'),path:el.querySelector('path').getAttribute('d'),width:el.getBoundingClientRect().width,height:el.getBoundingClientRect().height}));
  assert.deepEqual(chevron,modelChevron,'Chevron must exactly match the adjacent selector');
  for(const model of ['Neve Video']){
   await page.locator(trigger).click();
   await page.locator(panel).waitFor({state:'visible'});
   const sliders=page.locator(panel).getByRole('slider');
   assert.equal(await sliders.count(),2);
   const res=sliders.nth(0),dur=sliders.nth(1);
   assert((await res.boundingBox()).y < (await dur.boundingBox()).y);
   for (const [ri,resolution] of ['352p','480p','576p','672p'].entries()) {
    for (const [di,duration] of ['5s','8s','10s'].entries()) {
     for (const [slider,index,max] of [[res,ri,3],[dur,di,2]]) {
      const t=await slider.boundingBox();
      await page.mouse.click(t.x+12+(t.width-24)*index/max,t.y+t.height/2);
     }
     assert.equal(await res.getAttribute('aria-valuetext'),resolution);
     assert.equal(await dur.getAttribute('aria-valuetext'),duration);
     assert.match(await page.locator(trigger).innerText(),new RegExp(`${resolution}\\s*•\\s*${duration}`));
     assert.deepEqual(await page.evaluate(()=>[localStorage.getItem('neveai.videoResolution'),localStorage.getItem('neveai.videoDuration')]),[resolution,duration]);
    }
   }
   await dur.press('ArrowLeft');
   assert.equal(await dur.getAttribute('aria-valuetext'),'8s');
   const bounds=await page.locator(panel).boundingBox();
   assert(bounds.x>=0&&bounds.y>=0&&bounds.x+bounds.width<=viewport.width+1&&bounds.y+bounds.height<=viewport.height+1);
   for(const theme of ['dark','light']){
    await page.evaluate(theme=>document.documentElement.classList.toggle('dark',theme==='dark'),theme);
    await page.waitForTimeout(200);
    await page.screenshot({path:`${output}/${name}-${theme}-${model.endsWith('1.5')?'vdn':'original'}.png`});
   }
   await page.keyboard.press('Escape');
   await page.locator(panel).waitFor({state:'detached'});
   assert(await page.locator(trigger).evaluate(el=>el===document.activeElement));
   await page.locator(trigger).click();
   await page.mouse.click(viewport.width-5,100);
   await page.locator(panel).waitFor({state:'detached'});
   results.push({name,model,bounds,combinations:12});
  }
  await boot();
  assert.match(await page.locator(trigger).innerText(),/672p\s*•\s*8s/);
  assert.deepEqual(errors,[]);
  await context.close();
 }
 await fs.writeFile(`${output}/results.json`,JSON.stringify(results,null,2));
 console.log(JSON.stringify(results,null,2));
}finally{await browser?.close();}
