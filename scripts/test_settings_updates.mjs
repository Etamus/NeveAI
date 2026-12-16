import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import {chromium} from 'playwright';

const browser=await chromium.launch(process.env.TEST_BROWSER ? {executablePath:process.env.TEST_BROWSER} : {channel:'msedge'});
const results=[];
try {
 for(const mobile of [false,true])for(const theme of ['light','dark']){
  const context=await browser.newContext({viewport:mobile?{width:390,height:844}:{width:1440,height:1000},isMobile:mobile,hasTouch:mobile});
  const page=await context.newPage();const errors=[];page.on('pageerror',error=>{errors.push(error.message);console.error(error.stack);});
  await page.addInitScript(theme=>{localStorage.setItem('theme',theme);localStorage.setItem('neveai.language','pt-BR');},theme);
  let job={status:'completed',versions:{neve:'v1.0.0',llama:'b1'}};let selected=[];let preferences=null;let persisted=[];
  let stateGate;
  let availability={current_tag:'v3.1.83',latest_tag:'v999.0.0',neve_update_available:true,llama_cpp:{current_tag:'b1',latest_tag:'b999999',update_available:true}};
  await page.route('**/api/version/updates',route=>route.fulfill({json:availability}));
  await page.route('**/api/updater/**',async route=>{
   const action=new URL(route.request().url()).pathname.split('/').pop();
   if(action==='state' && stateGate)await stateGate;
   if(action==='download'){
    selected=route.request().postDataJSON().targets;job={status:'downloading',id:'fixture',targets:selected,progress:64,phase:selected.includes('llama')?'Baixando runtime.zip':'Baixando neve.zip',versions:{neve:'v999.0.0',llama:'b999999'}};
    job.components=Object.fromEntries(selected.map(id=>[id,{progress:64,phase:id==='llama'?'Baixando runtime.zip':'Baixando neve.zip'}]));
   }else if(action==='cancel'){
    const {id,target}=route.request().postDataJSON();assert.equal(id,job.id);assert(job.targets.includes(target));
    const remaining=job.targets.filter(name=>name!==target);
    job=remaining.length?{...job,targets:remaining}:{status:'idle'};
   }else if(action==='restart')job={...job,status:'restarting'};
   // A server from before component progress existed can return this first snapshot.
   const snapshot=action==='download' && selected.length===2 ? {...job,components:null} : job;
   await route.fulfill({json:snapshot});
  });
  await page.route(/\/api\/v1\/users\/user\/settings(?:\/update)?$/,async route=>{
   if(route.request().method()==='POST'){
    const body=route.request().postDataJSON();preferences={...preferences,...body.ui};persisted.push(body);await route.fulfill({json:body});
   }else{const response=await route.fetch();const data=await response.json();preferences??={...data.ui,showModelRuntimeToasts:true,showModelDownloadToasts:true,showErrorToasts:true,showUpdateToast:true,receiveLlamaUpdates:true,enableInterfaceNotifications:true};await route.fulfill({response,json:{...data,ui:preferences}});}
  });
  await page.goto('http://localhost:8080',{waitUntil:'networkidle'});
  await page.evaluate(theme=>document.documentElement.classList.toggle('dark',theme==='dark'),theme);
  await page.locator('[data-neve-toast-kind="update"]').getByRole('button',{name:/Detalhes|Details/}).click();
  await page.locator('#tab-updates').waitFor();
  await page.keyboard.press('Escape');
  const menu=async()=>{
   const user=page.getByRole('button',{name:/Usuário|User menu/i});
   if(!await user.isVisible()){await page.locator('.chat-navbar-sidebar button').click();}
   await user.click();
  };
  await menu();
  const menuItems=await page.getByRole('menuitem').allTextContents();
  const position=text=>menuItems.findIndex(value=>value.includes(text));
  assert(position('Personalização')>position('Perfil'));
  assert.equal(position('Sobre'),-1);
  await page.getByRole('menuitem').filter({hasText:'Configurações'}).click();
  const tab=async name=>{
   if(mobile && await page.locator('#tab-updates,#tab-notifications,#tab-about').isVisible().catch(()=>false)){
    const back=page.getByRole('button',{name:/Voltar|Back/}).last();if(await back.isVisible())await back.click();
   }
   await page.getByRole('tab',{name,exact:true}).click();
  };
  await tab(/Notificações|Notifications/);
  const switches=page.locator('#tab-notifications [role="switch"]');assert.equal(await switches.count(),4);
  const notificationWeights=await page.locator('#notification-master-label,#notification-runtime-label').evaluateAll(nodes=>nodes.map(node=>getComputedStyle(node).fontWeight));
  assert.deepEqual(notificationWeights,['400','400']);
  assert.deepEqual(await page.locator('#tab-notifications h3').allTextContents(),['Todas','Alertas']);
  if(!mobile){
   await tab('Geral');
   await page.getByRole('heading',{name:'Interface',exact:true}).waitFor();
   assert.equal(await page.locator('#stream-response-label').evaluate(node=>node.parentElement.parentElement.nextElementSibling.querySelector('[id]')?.id),'temp-chat-default-label');
   const divider=await page.locator('#settings-tabs-container').evaluate(node=>{
    const line=getComputedStyle(node,'::after');
    return [parseFloat(line.top),parseFloat(line.bottom),parseFloat(line.borderInlineEndWidth)];
   });
   assert(divider.every(v=>v>0),'the vertical divider should be inset at both ends');
   await tab('Notificações');
  }
  for(let i=0;i<4;i++)assert.equal(await switches.nth(i).getAttribute('aria-checked'),'true');
  await switches.nth(1).click();
  for(let i=0;i<100 && !persisted.length;i++)await page.waitForTimeout(100);
  assert.equal(await switches.nth(1).getAttribute('aria-checked'),'false');
  assert.equal(await switches.nth(2).getAttribute('aria-checked'),'true');
  await switches.nth(0).click();
  for(let i=1;i<4;i++){assert(await switches.nth(i).isDisabled());assert.equal(await switches.nth(i).getAttribute('aria-checked'),'false');}
  await page.waitForTimeout(300);
  const disabledVisual=await switches.evaluateAll(nodes=>nodes.map(node=>({checked:node.getAttribute('aria-checked'),color:getComputedStyle(node).backgroundColor})));
  assert(disabledVisual.every(value=>value.checked==='false'&&!['rgb(37, 99, 235)','rgb(59, 130, 246)'].includes(value.color)),JSON.stringify(disabledVisual));
  await page.screenshot({path:`logs/settings-master-off-${mobile?'mobile':'desktop'}-${theme}.png`});
  await tab('Atualizações');
  const updateNotifications=page.getByRole('switch',{name:'Notificar sobre novas atualizações',exact:true});
  assert(await updateNotifications.isDisabled());assert.equal(await updateNotifications.getAttribute('aria-checked'),'false');
  await page.reload({waitUntil:'networkidle'});await menu();await page.getByRole('menuitem').filter({hasText:'Configurações'}).click();
  await tab(/Notificações|Notifications/);
  assert.equal(await switches.nth(0).getAttribute('aria-checked'),'false');
  for(let i=1;i<4;i++)assert(await switches.nth(i).isDisabled());
  await switches.nth(0).click();
  assert.equal(await switches.nth(1).getAttribute('aria-checked'),'false');
  assert.equal(await switches.nth(2).getAttribute('aria-checked'),'true');
  assert.equal(await switches.nth(3).getAttribute('aria-checked'),'true');
  await page.screenshot({path:`logs/settings-notifications-${mobile?'mobile':'desktop'}-${theme}.png`});
  await tab('Atualizações');
  const card=id=>page.locator('[data-update-component="'+id+'"]');
  const cards=page.locator('[data-update-component]');
  await card('neve').getByText('v999.0.0',{exact:true}).waitFor();
  assert.deepEqual(await cards.locator('h4').allTextContents(),['Neve','llama.cpp']);
  assert.equal(await cards.locator('header img').count(),2);
  await cards.locator('header img').evaluateAll(imgs=>Promise.all(imgs.map(img=>img.decode())));
  await page.locator('#tab-updates').getByRole('heading',{name:'Instalações',exact:true}).waitFor();
  assert.equal(await cards.locator('header p[title]').count(),0);
  const [left,right]=await cards.evaluateAll(nodes=>nodes.map(n=>n.getBoundingClientRect().toJSON()));
  assert(left.right<right.left && left.y===right.y && left.height===right.height);
  assert.equal(await cards.locator('.update-action svg').count(),2);
  assert.equal(await cards.locator('[data-update-phase] svg[aria-hidden="true"]').count(),2);
  await page.screenshot({path:`logs/settings-updates-available-${mobile?'mobile':'desktop'}-${theme}.png`});
  const llama=page.getByRole('switch',{name:'Receber atualizações do llama.cpp',exact:true});
  const all=page.getByRole('button',{name:'Atualizar tudo',exact:true});
  const initialHeights=await cards.evaluateAll(nodes=>nodes.map(n=>n.offsetHeight));
  const measure=nodes=>nodes.map(n=>[n.offsetWidth,...[...n.children].map(x=>[x.offsetHeight,x.textContent.trim(),getComputedStyle(x).minHeight])]);
  const idleLayout=await cards.evaluateAll(measure);
  const observeCards=()=>cards.evaluateAll(async nodes=>{
   await Promise.all(nodes.map(n=>n.querySelector('header img').decode()));
   const snapshots=nodes.map(n=>({n,logo:n.querySelector('header img'),box:n.getBoundingClientRect()}));
   let error='';
   let frame;
   function sample(){
    for(const {n,logo,box} of snapshots){
     const r=n.getBoundingClientRect();
     if(!n.isConnected || n.querySelector('header img')!==logo || !logo.complete ||
        Math.abs(r.top-box.top)>0.5 || Math.abs(r.height-box.height)>0.5)error ||= JSON.stringify({connected:n.isConnected,sameLogo:n.querySelector('header img')===logo,loaded:logo.complete,before:[box.top,box.height],now:[r.top,r.height],text:n.innerText});
    }
    frame=requestAnimationFrame(sample);
   }
   sample();
   window.finishCardObservation=()=>{cancelAnimationFrame(frame);return error;};
  });
  const verifyCards=async()=>assert.equal(await page.evaluate(()=>window.finishCardObservation()),'');
  await observeCards();
  await all.click();assert.deepEqual(selected,['neve','llama']);
  await card('neve').getByRole('progressbar').waitFor();await card('llama').getByRole('progressbar').waitFor();
  assert.deepEqual(await cards.evaluateAll(nodes=>nodes.map(n=>n.offsetHeight)),initialHeights,JSON.stringify({idleLayout,activeLayout:await cards.evaluateAll(measure)}));
  assert.equal(await page.locator('#tab-updates progress:not(article progress)').count(),0);
  await card('llama').getByRole('button',{name:/Cancelar/}).click();
  await card('llama').getByRole('progressbar').waitFor({state:'hidden'});
  assert(await card('neve').getByRole('progressbar').isVisible());
  await card('neve').getByRole('button',{name:/Cancelar/}).click();await all.waitFor();
  await verifyCards();
  if(theme==='light'){
   await llama.click();await card('llama').getByText('Atualizações desativadas',{exact:true}).waitFor();
   assert.equal(await card('llama').locator('[data-update-phase] svg').count(),1);
   assert.equal(await card('llama').getByRole('button').count(),0);
   assert.equal(await all.count(),0);
   assert.equal((await card('neve').boundingBox()).width,left.width);
   for(let i=0;i<100 && !persisted.some(body=>body.ui.receiveLlamaUpdates===false);i++)await page.waitForTimeout(50);
   assert(persisted.some(body=>body.ui.receiveLlamaUpdates===false));
   await page.reload({waitUntil:'networkidle'});await menu();await page.getByRole('menuitem').filter({hasText:'Configurações'}).click();await tab('Atualizações');
   assert.equal(await llama.getAttribute('aria-checked'),'false');
  }
  const target=theme==='light'?'neve':'llama', other=target==='neve'?'llama':'neve';
  await card(target).getByRole('button',{name:/Atualizar agora/}).click();
  assert.deepEqual(selected,[target]);
  await card(target).getByRole('progressbar').waitFor();
  assert(await llama.isDisabled());
  assert.equal(await card(target).getByRole('progressbar').getAttribute('value'),'64');
  assert.deepEqual(await cards.evaluateAll(nodes=>nodes.map(n=>n.offsetHeight)),initialHeights,JSON.stringify(await cards.evaluateAll(measure)));
  assert.equal(await card(target).locator('header p').isVisible(),false);
  assert.equal(await card(target).locator('header img').isVisible(),false);
  assert.equal(await card(other).locator('header img').isVisible(),true);
  assert.equal(await card(target).locator('h4').innerText(),target==='llama'?'Atualizando llama.cpp':'Atualizando Neve');
  const track=await card(target).getByRole('progressbar').boundingBox();
  const phase=await card(target).locator('[data-update-phase]').boundingBox();
  assert(phase.y>=track.y+track.height);
  assert.equal(await card(other).getByRole('progressbar').count(),0);
  if(theme==='dark')assert.equal(await card(other).getByRole('button').count(),0);
  await page.screenshot({path:`logs/settings-updates-downloading-${mobile?'mobile':'desktop'}-${theme}.png`});
  const beforeRevisit=await card(target).boundingBox();
  await tab('Notificações');
  let releaseState;
  stateGate=new Promise(resolve=>{releaseState=resolve;});
  try{
   await tab('Atualizações');
   assert(await card(target).getByRole('progressbar').isVisible());
   assert.deepEqual(await card(target).boundingBox(),beforeRevisit);
  }finally{stateGate=null;releaseState();}
  await observeCards();
  job={...job,status:'ready',progress:100,targets:theme==='dark'?['neve','llama']:[target]};
  const restart=page.getByRole('button',{name:'Reiniciar agora',exact:true});
  await restart.waitFor();
  assert.equal(await cards.locator('.update-action').count(),0);
  await verifyCards();
  await page.reload({waitUntil:'networkidle'});await menu();await page.getByRole('menuitem').filter({hasText:'Configurações'}).click();await tab('Atualizações');
  await restart.click();
  await card(target).getByText('Reiniciando...', {exact:true}).waitFor();
  if(theme==='dark')await card(other).getByText('Reiniciando...', {exact:true}).waitFor();
  await tab('Sobre');assert.equal(await page.locator('#tab-about button').filter({hasText:/Atualizar/}).count(),0);
  await page.keyboard.press('Escape');await menu();
  await page.getByRole('menuitem').filter({hasText:'Personalização'}).click();await page.locator('#tab-personalization').waitFor();
  await page.keyboard.press('Escape');await menu();
  assert.equal(await page.getByRole('menuitem').filter({hasText:'Sobre'}).count(),0);
  await page.getByRole('menuitem').filter({hasText:'Configurações'}).click();await tab('Sobre');await page.locator('#tab-about').waitFor();
  job={status:'completed'};availability={current_tag:'v3.1.83',latest_tag:'v3.1.83',neve_update_available:false,llama_cpp:{current_tag:'b1',latest_tag:'b1',update_available:false}};
  await page.reload({waitUntil:'networkidle'});await menu();await page.getByRole('menuitem').filter({hasText:'Configurações'}).click();await tab('Atualizações');
  await card('neve').getByText('Tudo está atualizado',{exact:true}).waitFor();
  assert.equal(await cards.count(),2);
  assert.equal(await cards.locator('[data-update-phase] svg').count(),2);
  assert.equal(await cards.locator('button').count(),0);
  await page.screenshot({path:`logs/settings-updates-current-${mobile?'mobile':'desktop'}-${theme}.png`});
  assert(persisted.some(body=>body.ui.showModelRuntimeToasts===false),JSON.stringify(persisted));
  assert.deepEqual(errors,[]);
  results.push({mobile,theme,selected,errors,notifications:4,masterRestores:true,restart:true});await context.close();
 }
 await fs.writeFile('logs/settings-updates-visual.json',JSON.stringify(results,null,2));console.log(JSON.stringify(results));
}finally{await browser.close();}
