import fs from 'node:fs/promises';
import {constants} from 'node:fs';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {chromium} from '../logs/ui-image-26/node_modules/playwright/index.mjs';
const dir=new URL('../src/routes/__selection_reasoning/',import.meta.url),file=new URL('+page.svelte',dir);
let browser,server,finishLayoutStream;const results=[];
await fs.mkdir(dir,{recursive:true});await fs.copyFile(new URL('./fixtures/selection-reasoning.svelte',import.meta.url),file,constants.COPYFILE_EXCL);
try{
 server=await createServer({plugins:[{name:'selection-sse-fixture',configureServer(server){server.middlewares.use((req,res,next)=>{
  if(!req.url?.startsWith('/__selection_sse'))return next();
  const kind=new URL(req.url,'http://localhost').searchParams.get('kind');
  res.setHeader('Content-Type','text/event-stream');res.setHeader('Access-Control-Allow-Origin','*');res.flushHeaders();
  if(kind==='layout'){
   res.write('data: '+JSON.stringify({choices:[{delta:{content:'Paragraph.\n\n'.repeat(40)+'Last line.'}}]})+'\n\n');
   finishLayoutStream=()=>res.end('data: [DONE]\n\n');
   return;
  }
  const delta=kind==='structured'?{reasoning_content:'Private thought.\n'.repeat(30)}:{content:'<think>Private thought.\n'.repeat(1)};
  res.write('data: '+JSON.stringify({choices:[{delta}]})+'\n\n');
  const timer=setTimeout(()=>{res.end('data: '+JSON.stringify({choices:[{delta:{content:(kind==='structured'?'':'</think>')+'Answer.'}}]})+'\n\ndata: [DONE]\n\n');},1500);
  res.on('close',()=>clearTimeout(timer));
 });}}],server:{port:5188,strictPort:true,watch:{ignored:['**/logs/**','**/scripts/**','**/docs/**']}}});await server.listen();browser=await chromium.launch();
 for (const width of [1440,390]) {
  const page=await browser.newPage({viewport:{width,height:900}});
  await page.route('**/api/chat/completions',r=>r.continue({url:'http://localhost:5188/__selection_sse?kind=layout'}));
  await page.goto('http://localhost:5188/__selection_reasoning');
  await page.waitForFunction(()=>window.__selectionSetModel);
  await page.locator('main p').first().evaluate(e=>{const r=document.createRange();r.selectNodeContents(e);getSelection().removeAllRanges();getSelection().addRange(r);e.dispatchEvent(new MouseEvent('mouseup',{bubbles:true}));});
  const menu=page.locator('#floating-buttons-selection-reasoning');
  await menu.getByRole('button').click();
  const input=menu.locator('input'),submit=menu.getByRole('button');
  await page.evaluate(()=>document.fonts.ready);
  const box=await menu.boundingBox(),i=await input.boundingBox(),b=await submit.boundingBox();
  const topGap=b.y-box.y,bottomGap=box.y+box.height-b.y-b.height,rightGap=box.x+box.width-b.x-b.width;
  assert(Math.max(topGap,bottomGap,rightGap)-Math.min(topGap,bottomGap,rightGap)<0.1,'Equal insets around the send button');
  for(const theme of ['light','dark']){
  await page.evaluate(t=>document.documentElement.classList.toggle('dark',t==='dark'),theme);
  let placeholderCenter;
  for(const filled of [false,true]){
  await input.fill(filled?await input.getAttribute('placeholder'):'');
  const capture=await menu.screenshot({path:`logs/selection-question-${width}${theme==='dark'?'-dark':''}${filled?'-filled':''}.png`,caret:'hide',animations:'disabled'});
  const ink=await page.evaluate(async ({data,box,b})=>{
   const img=new Image();img.src='data:image/png;base64,'+data;await img.decode();
   const canvas=document.createElement('canvas');canvas.width=img.width;canvas.height=img.height;
   const ctx=canvas.getContext('2d');ctx.drawImage(img,0,0);
   const {data:p}=ctx.getImageData(0,0,img.width,img.height);
   let weight=0,total=0;
   for(let y=3;y<img.height-3;y++){
    const background=p[4*(y*img.width+Math.floor(img.width*.7))];
    for(let x=Math.ceil(img.width*.04);x<img.width*.6;x++){
     const w=Math.abs(p[4*(y*img.width+x)]-background);
     if(w>10){weight+=w;total+=(y+0.5)*w;}
    }
   }
   const cx=Math.round(b.x-box.x+b.width/2),cy=Math.round(b.y-box.y+b.height/2);
   const bg=p[4*(cy*img.width+cx-Math.round(b.width*.32))];
   const rows=[],circle=[];
   for(let y=3;y<img.height-3;y++){
    const field=p[4*(y*img.width+Math.floor(img.width*.7))];
    if(Math.abs(p[4*(y*img.width+cx)]-field)>14 || Math.abs(p[4*(y*img.width+cx-4)]-field)>14)circle.push(y);
    if(Math.abs(y-cy)>b.height*.28)continue;
    for(let x=cx-7;x<=cx+7;x++)if(Math.abs(p[4*(y*img.width+x)]-bg)>12){rows.push(y);break;}
   }
   const mid=ys=>(ys[0]+ys.at(-1)+1)/2;
   return {text:total/weight,arrow:mid(rows),button:mid(circle)};
  },{data:capture.toString('base64'),box,b});
  console.log('Optical centers',width,theme,filled,ink);
  if(filled)assert(Math.abs(placeholderCenter-ink.text)<0.5,'Typing must preserve the placeholder baseline');
  else placeholderCenter=ink.text;
  assert(Math.abs(ink.text-ink.button)<=1 && Math.abs(ink.text-ink.arrow)<=1,'Align visible lettering with the send button and its glyph');
  }
  }
  const center=r=>r.y+r.height/2;
  await input.fill('Why is this selected sentence interesting to the reader?');
  await input.press('Enter');
  const response=menu.locator('[data-selection-response]');
  await response.getByText('Last line.',{exact:true}).waitFor();
  const before=await menu.boundingBox();
  finishLayoutStream();
  await menu.getByRole('button',{name:/^(Add|Adicionar)$/}).waitFor();
  const after=await menu.boundingBox();
  const bottom=await response.evaluate(el=>{el.scrollTop=el.scrollHeight;return el.getBoundingClientRect().bottom-el.querySelector('p:last-of-type').getBoundingClientRect().bottom;});
  console.log({width,inputOffset:center(i)-center(box),sendOffset:center(b)-center(box),heightChange:after.height-before.height,bottom});
  await menu.screenshot({path:`logs/selection-answer-${width}.png`});
  assert(Math.abs(center(i)-center(box))<=1 && Math.abs(center(b)-center(box))<=1);
  assert.equal(after.height,before.height);
  assert(bottom>=0 && bottom<=6,'Excess blank space after the last paragraph');
  await page.close();
 }
 const cases=[['plain',[{content:'Answer.'}]],['structured',[{reasoning_content:'Private thought.\n'.repeat(30)},{content:'Answer.'}]],['inline',[{content:'<thi'},{content:'nk>Private thought.'},{content:'</think>Answer.'}]],['harmony',[{content:'<|channel|>analysis<|message|>Private thought.'},{content:'<|channel|>final<|message|>Answer.'}]],['normalized',[{content:'<details type="reasoning" done="true">\n<summary>Thought</summary>\n\n> Private thought.\n</details>\n\nAnswer.'}]]];
 for(const viewport of [{width:1440,height:1000},{width:390,height:844}])for(const effort of [false,true])for(const [kind,deltas] of cases){
  const page=await browser.newPage({viewport});const errors=[],requests=[];page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/api/chat/completions',async route=>{requests.push(route.request().postDataJSON());await route.fulfill({contentType:'text/event-stream',body:deltas.map(delta=>'data: '+JSON.stringify({choices:[{delta}]})+'\n\n').join('')+'data: [DONE]\n\n'});});
  await page.goto('http://localhost:5188/__selection_reasoning',{waitUntil:'domcontentloaded',timeout:90000});await page.waitForFunction(()=>window.__selectionSetModel);await page.waitForTimeout(150);
  const id=effort?'local/gpt-oss-20b':'local/selection-test';await page.evaluate(id=>window.__selectionSetModel({id,name:id}),id);
  await page.locator('main p').first().evaluate(e=>{const r=document.createRange();r.selectNodeContents(e);getSelection().removeAllRanges();getSelection().addRange(r);e.dispatchEvent(new MouseEvent('mouseup',{bubbles:true}));});
  const menu=page.locator('#floating-buttons-selection-reasoning');await menu.waitFor({state:'visible'});
  assert.equal(await menu.locator('button').count(),1);assert.equal(await menu.locator('svg').count(),0);
  const picked=await page.evaluate(()=>window.getSelection().toString().trim());
  await menu.getByRole('button',{name:/Ask Neve|Perguntar à Neve/}).click();
  await menu.locator('input').fill('My question');await menu.locator('input').press('Enter');
  const response=menu.locator('[data-selection-response]');await response.waitFor();await page.waitForFunction(()=>document.querySelector('[data-selection-response]')?.textContent.includes('Answer.'));
  assert.equal(requests.length,1);assert.equal(requests[0].model,id);assert.equal(requests[0].params.reasoning_mode,'quick');assert.equal(requests[0].params.no_think,!effort);assert.equal(requests[0].params.reasoning_unlimited,false);
  assert.deepEqual(await page.evaluate(()=>window.__selectionPrepared),[id]);
  if(kind!=='plain'){
   const reasoning=response.locator('.reasoning-text');assert.equal(await reasoning.count(),1);
   const outside=await response.evaluate(e=>{const clone=e.cloneNode(true);clone.querySelectorAll('.reasoning-text').forEach(n=>n.remove());return clone.textContent;});assert(!outside.includes('Private thought'),'Reasoning leaked into answer');
   await response.locator('.reasoning-header').click();await page.waitForTimeout(180);
   assert((await reasoning.innerText()).includes('Private thought'));
  }
  assert.equal(await response.evaluate(e=>e.scrollWidth<=e.clientWidth+1),true,'Response overflowed horizontally');
  if(effort&&kind==='structured')await page.screenshot({path:`logs/selection-reasoning-${viewport.width}.png`});
  const addedButton=menu.getByRole('button',{name:/^(Adicionar|Add)$/});
  assert.equal(await addedButton.innerText(),'');assert.equal(await addedButton.locator('svg').count(),1);
  assert.equal(await response.getByRole('button',{name:/^(Adicionar|Add)$/}).count(),0);
  await addedButton.click();
  const added=JSON.parse(await page.locator('#selection-added').innerText());assert.equal(added.modelId,id);assert(added.messages[1].content.includes('Answer.'));
  assert.equal(added.messages[0].content,`⤷ ${picked}\nMy question`);
  if(kind!=='plain')assert(added.messages[1].content.includes('<details type="reasoning"'));
  assert.deepEqual(errors,[]);results.push({viewport,effort,kind});
  await page.close();
 }
 for(const viewport of [{width:1440,height:1000},{width:390,height:844}])for(const effort of [false,true])for(const kind of ['structured','inline']){
  const page=await browser.newPage({viewport});const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/api/chat/completions',r=>r.continue({url:`http://localhost:5188/__selection_sse?kind=${kind}`}));
  await page.goto('http://localhost:5188/__selection_reasoning',{waitUntil:'domcontentloaded',timeout:90000});await page.waitForFunction(()=>window.__selectionSetModel);
  await page.evaluate(effort=>window.__selectionSetModel({id:effort?'gpt-oss':'local/selection-test'}),effort);
  await page.locator('main p').first().evaluate(e=>{const r=document.createRange();r.selectNodeContents(e);getSelection().removeAllRanges();getSelection().addRange(r);e.dispatchEvent(new MouseEvent('mouseup',{bubbles:true}));});
  const menu=page.locator('#floating-buttons-selection-reasoning');await menu.waitFor({state:'visible'});await menu.getByRole('button',{name:/Ask Neve|Perguntar à Neve/}).click();await menu.locator('input').fill('My question');await menu.locator('input').press('Enter');
  const response=menu.locator('[data-selection-response]'),reason=response.locator('.reasoning-text');await reason.waitFor({state:'attached'});
  const closed=await reason.evaluate(e=>{const box=e.closest('[aria-hidden]');return{hidden:box.getAttribute('aria-hidden'),height:box.getBoundingClientRect().height};});
  assert.equal(closed.hidden,'true');assert(closed.height<=0.5,'Closed reasoning is not clipped');
  const liveOutside=await response.evaluate(e=>{const c=e.cloneNode(true);c.querySelectorAll('.reasoning-text').forEach(n=>n.remove());return c.textContent;});assert(!liveOutside.includes('Private thought'),'Live reasoning leaked outside block');
  await response.locator('.reasoning-header').click();await page.waitForTimeout(180);assert((await reason.evaluate(e=>e.closest('[aria-hidden]').getBoundingClientRect().height))>30);
  await page.waitForFunction(()=>document.querySelector('[data-selection-response]')?.textContent.includes('Answer.'));await page.waitForTimeout(200);
  assert.equal(await reason.evaluate(e=>e.closest('[aria-hidden]')?.getAttribute('aria-hidden')),'true','Completed reasoning did not close');
  const outside=await response.evaluate(e=>{const c=e.cloneNode(true);c.querySelectorAll('.reasoning-text').forEach(n=>n.remove());return c.textContent;});assert(!outside.includes('Private thought'));
  assert.deepEqual(errors,[]);results.push({viewport,effort,kind,live:true});await page.close();
 }
 await fs.writeFile('logs/selection-reasoning-visual.json',JSON.stringify(results,null,2));console.log('PASS',results.length,'selection cases');
}finally{await browser?.close();await server?.close();await fs.unlink(file);await fs.rmdir(dir);}
