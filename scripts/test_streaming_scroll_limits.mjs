import fs from 'node:fs/promises';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import path from 'node:path';
import {spawn} from 'node:child_process';
import {chromium} from '../logs/ui-image-26/node_modules/playwright/index.mjs';
import { installMobileOfflineApi } from './fixtures/mobile-offline-api.mjs';

const hook=`
onMount(()=>{
 const scrollDescriptor=Object.getOwnPropertyDescriptor(Element.prototype,'scrollTop');
 const installScrollWriteAudit=()=>{
  const scrollViewport=messagesContainerElement;
  if(scrollViewport&&!Object.getOwnPropertyDescriptor(scrollViewport,'scrollTop')&&scrollDescriptor?.get&&scrollDescriptor?.set)Object.defineProperty(scrollViewport,'scrollTop',{configurable:true,get(){return scrollDescriptor.get.call(this);},set(value){const from=scrollDescriptor.get.call(this);if(Math.abs(value-from)>0.5)window.__scrollWrites?.push({at:performance.now(),from,to:value,stack:new Error().stack});scrollDescriptor.set.call(this,value);}});
 };
 window.__scrollAudit={async seed(value,media=null){
  cancelGenerationAnchorRAF();releaseGeneratingMessageAnchor();cancelMessagesBottomWheelLock();
  generationBottomSpacerHeight=0;generationSpacerScrollLimit=null;generationSpacerScrollAllowance=null;
  selectedModels=['layout-test'];models.set([{id:'layout-test',name:'Test',info:{meta:{capabilities:{}}}}]);
  if(media){value.messages.tail.content='';value.messages.tail.statusHistory=[{action:media,done:false,progress:25,width:768,height:512}];}
  history=value;autoScroll=false;generating=false;taskIds=['fixture'];await tick();installScrollWriteAudit();await waitForLayout(4);
  if(media)await anchorVisualMediaGeneration('prompt','tail');else await anchorGeneratingMessageTop('prompt','tail',{stabilizeAcrossFrames:false});await waitForLayout(3);
  },async chunk(content){await chatCompletionEventHandler({content},history.messages.tail,'layout-fixture');},
 async overshoot(){const limit=Math.max(textGenerationAnchorScrollTop??0,getMaxScrollWithoutGenerationSpacer());generationBottomSpacerHeight+=120;textGenerationAnchorUserMoved=true;flushSync();messagesContainerElement.scrollTop=limit+80;lastMessagesScrollTop=messagesContainerElement.scrollTop;await waitForLayout(2);},
 async finish(){await chatCompletionEventHandler({done:true},history.messages.tail,'layout-fixture');},
 enableAutoScroll(){autoScroll=true;},
 async pendingCodeFollow(){
  releaseGeneratingMessageAnchor();
  lastCodeBlockScrollAt=performance.now();
  autoScroll=true;
  scheduleStreamingAwareScrollToBottom('tail');
  autoScroll=false;
  return messagesContainerElement.scrollTop;
 },
 state(){const row=messagesContainerElement.querySelector('[role="log"] > :first-child');const first=row?.querySelector('[role="listitem"]')??row;return {top:messagesContainerElement.scrollTop,last:lastMessagesScrollTop,max:getMessagesMaxScrollTop(),natural:getMaxScrollWithoutGenerationSpacer(),spacer:generationBottomSpacerHeight,anchor:textGenerationAnchorScrollTop,moved:textGenerationAnchorUserMoved,scrollbarHidden:messageScrollbarHidden,firstTop:first?.getBoundingClientRect().top,viewportTop:messagesContainerElement.getBoundingClientRect().top};}
 };return()=>delete window.__scrollAudit;
});`;
const transcript=(count)=>{const messages={};let parent=null;for(let i=0;i<count;i++){const id='old-'+i;messages[id]={id,parentId:parent,childrenIds:[],role:i%2?'assistant':'user',content:'Previous paragraph. '.repeat(30),done:true,model:'layout-test'};if(parent)messages[parent].childrenIds=[id];parent=id;}if(parent)messages[parent].childrenIds=['prompt'];messages.prompt={id:'prompt',parentId:parent,childrenIds:['tail'],role:'user',content:'Write a detailed response.',done:true};messages.tail={id:'tail',parentId:'prompt',childrenIds:[],role:'assistant',model:'layout-test',content:'First paragraph.',done:false};return{messages,currentId:'tail'};};
async function testWheelInChatMargin(page) {
 const source='Paragraph before the code.\n\n'.repeat(35)+'```js\n// Start';
 await page.evaluate(v=>window.__scrollAudit.seed(v),transcript(8));
 await page.evaluate(s=>window.__scrollAudit.chunk(s),source);
 const code=page.locator('#message-tail pre.code-scroll');
 await code.waitFor();
 const point=await code.evaluate(pre=>{
  const chat=pre.closest('#messages-container'), bounds=chat.getBoundingClientRect();
  const shell=pre.closest('.code-shell').getBoundingClientRect();
  const y=Math.round(bounds.top+bounds.height/2);
  for(let x=Math.ceil(bounds.left+chat.clientLeft+1);x<shell.left;x++){
   if(chat.contains(document.elementFromPoint(x,y)))return {x,y};
  }
  throw Error('No hit-testable chat margin to the left of the code');
 });
 await page.mouse.move(point.x,point.y);
 await page.mouse.wheel(0,30000);
 await page.waitForFunction(()=>{const {top,max}=window.__scrollAudit.state();return max-top<=1;});
 // Keep the pointer beside the visible code at the bottom, not over a scrollbar or the composer.
 const y=await code.evaluate((pre,x)=>{
  const chat=pre.closest('#messages-container'), r=pre.getBoundingClientRect();
  for(let y=Math.floor((r.top+r.bottom)/2);y<r.bottom;y++){
   if(chat.contains(document.elementFromPoint(x,y)))return y;
  }
  throw Error('Code is not visible beside the chat margin');
 },point.x);
 await page.mouse.move(point.x,y);
 await code.evaluate((pre,source)=>{
  const chat=pre.closest('#messages-container'), shell=pre.closest('.code-shell');
  let running=true,frame,phase;
  const phases=[];
  const sample=()=>{
   phase?.frames.push({top:chat.scrollTop,max:chat.scrollHeight-chat.clientHeight,
    inner:pre.scrollTop,length:pre.textContent.length});
  };
  const paint=()=>{sample();frame=requestAnimationFrame(paint);};
  const wheel=e=>{
   if(!phase)return;
   const r=shell.getBoundingClientRect();
   phase.wheels.push({dy:e.deltaY,margin:e.isTrusted && chat.contains(e.target) &&
    !e.composedPath().includes(shell) && (e.clientX<r.left || e.clientX>=r.right),
    beside:e.clientY>=r.top && e.clientY<r.bottom});
  };
  window.addEventListener('wheel',wheel,{capture:true,passive:true});
  paint();
  const stream=(async()=>{
   for(let i=0;running;i++){
    source+='\nconst line'+i+' = '+i+';';
    await window.__scrollAudit.chunk(source);
    await new Promise(r=>setTimeout(r,42));
   }
  })();
  window.__marginAudit={
   begin(name){sample();phase={name,frames:[],wheels:[]};phases.push(phase);sample();},
   async stop(){sample();running=false;cancelAnimationFrame(frame);window.removeEventListener('wheel',wheel,true);
    await stream;delete window.__marginAudit;return phases;}
  };
 },source);
 const drive=async(name,delta,count)=>{
  await page.evaluate(name=>window.__marginAudit.begin(name),name);
  for(let i=0;i<count;i++){await page.mouse.wheel(0,delta);await page.waitForTimeout(70);}
 };
 let phases;
 try{
  await drive('growing-bottom',240,16);
  await drive('at-bottom',96,4);
  await drive('up',-60,4);
  await drive('down',38,3);
  await drive('up-again',-52,3);
  await drive('back-to-bottom',96,5);
  await drive('hold-bottom',96,4);
  await drive('leave-bottom',-44,4);
 }finally{
  phases=await page.evaluate(()=>window.__marginAudit.stop());
 }
 const summary=[];
 for(const {name,frames,wheels} of phases){
  const first=frames[0],last=frames.at(-1);
  assert(wheels.length && wheels.every(w=>w.margin),name+': wheel missed the chat margin');
  assert(last.length>first.length,name+': active fence did not grow');
  const direction=Math.sign(wheels[0].dy);
  assert(frames.every(f=>f.inner===0),name+': wheel moved the code');
  for(let i=1;i<frames.length;i++){
   assert(direction*(frames[i].top-frames[i-1].top)>=-0.5,
    name+': chat reversed at frame '+i+' ('+frames[i-1].top+' -> '+frames[i].top+')');
  }
  if(name==='growing-bottom'){
   assert(last.max>first.max+60 && wheels.some(w=>w.beside),'did not exercise the growing lower limit beside the code');
  }else if(name==='at-bottom' || name==='hold-bottom'){
   assert(frames.every(f=>Math.abs(f.top-first.top)<=0.5 && f.max-f.top<=1),name+': chat drifted at the bottom');
  }else{
   const expected=Math.max(0,Math.min(last.max,first.top+wheels.reduce((sum,w)=>sum+w.dy,0)));
   assert(Math.abs(last.top-expected)<=1 && direction*(last.top-first.top)>30,name+': chat did not follow the wheel');
  }
  if(name==='back-to-bottom')assert(last.max-last.top<=1,'did not reach the lower limit again');
  summary.push({name,start:first.top,end:last.top,max:last.max,wheels:wheels.length,frames:frames.length});
 }
 await page.evaluate(()=>window.__scrollAudit.finish());
 return summary;
}

let server,browser,host,native;const results=[];
try{
 server=await createServer({plugins:[{name:'stream-scroll-audit',enforce:'pre',async load(id){if(id.endsWith('/src/lib/components/chat/Chat.svelte'))return(await fs.readFile(id,'utf8')).replace('void fitGenerationSpacerToViewport(desiredTop, true);','window.__positionRepairs?.push({at:performance.now(),from:messagesContainerElement.scrollTop,to:desiredTop});\nvoid fitGenerationSpacerToViewport(desiredTop, true);').replace('</script>',hook+'\n</script>');if(id.endsWith('/src/lib/utils/streamingTextFade.ts'))return(await fs.readFile(id,'utf8')).replace('if (!from) clear();','if (!from && previous) window.__fadeResets?.push({previous,text});\nif (!from) clear();');}}],server:{port:5188,strictPort:true,hmr:false,watch:{ignored:['**/logs/**','**/scripts/**','**/docs/**']}}});await server.listen();
 if(process.env.SCROLL_NATIVE){
  const installed=JSON.parse(await fs.readFile('.desktop/installed.json','utf8'));
  host=spawn(path.resolve('.desktop',installed.host),['--root',process.cwd(),'--runtime',path.resolve('.desktop',installed.runtime),'--profile',path.resolve('logs/stream-native/profile'),'--url','http://localhost:5188'],{windowsHide:true,env:{...process.env,NEVE_WEBVIEW2_TEST_MODE:'1',NEVE_WEBVIEW2_DEBUG_PORT:'9233'}});
  for(let i=0;i<150;i++){try{browser=await chromium.connectOverCDP('http://127.0.0.1:9233');break;}catch{await new Promise(r=>setTimeout(r,200));}}
  assert(browser,'Native WebView2 did not expose its test endpoint');
  if(process.env.SCROLL_PHYSICAL){
   native=spawn('powershell.exe',['-NoProfile','-ExecutionPolicy','Bypass','-File','scripts/native_hover_input.ps1','-WindowProcessId',String(host.pid)],{windowsHide:true});
   await new Promise((resolve,reject)=>{native.stdout.on('data',b=>{if(String(b).includes('READY'))resolve();});native.stderr.on('data',b=>console.error(String(b)));native.on('exit',c=>{if(c)reject(Error('Native input failed'));});});
  }
 }else browser=await chromium.launch({headless:!process.env.SCROLL_HEADED,ignoreDefaultArgs:['--hide-scrollbars'],args:process.env.SCROLL_SMOOTH?['--enable-smooth-scrolling']:[]});
 for(const viewport of process.env.SCROLL_NATIVE?[{width:1440,height:1000}]:[{width:1440,height:1000},{width:390,height:844}]){
  const touchCodeTest=!!process.env.SCROLL_CODE_ONLY && !process.env.SCROLL_NATIVE && viewport.width===390;
  const page=process.env.SCROLL_NATIVE?browser.contexts()[0].pages()[0]:await browser.newPage({viewport,hasTouch:touchCodeTest});
  if(process.env.SCROLL_NATIVE)await page.setViewportSize(viewport);
  if(process.env.SCROLL_CPU){const cdp=await page.context().newCDPSession(page);await cdp.send('Emulation.setCPUThrottlingRate',{rate:Number(process.env.SCROLL_CPU)});}
  page.setDefaultTimeout(60000);const errors=[];page.on('pageerror',e=>errors.push(e.message));
  if(process.env.SCROLL_OFFLINE)await installMobileOfflineApi(page);
  else await page.route('**/api/**',r=>r.request().method()==='GET'||r.request().url().includes('/auths/')?r.continue():r.fulfill({json:{}}));
  await page.goto('http://localhost:5188',{waitUntil:'domcontentloaded',timeout:90000});await page.waitForFunction(()=>window.__scrollAudit);await page.evaluate(()=>document.fonts.ready);
  if(process.env.SCROLL_SAVED_CODE_CHAT){
   const response=await fetch('http://127.0.0.1:8080/api/v1/chats/'+encodeURIComponent(process.env.SCROLL_SAVED_CODE_CHAT));
   assert(response.ok);
   const {chat}=await response.json();
   const original=chat.history.messages[chat.history.currentId];
   const full=original.content;
   const fence=/^ {0,3}(?:`{3,}|~{3,})[a-z][^\n]*\n/m.exec(full);
   assert(fence,'Saved reply needs a fenced code block');
   const opening=fence.index+fence[0].length;
   const closing=full.indexOf('\n'+fence[0][0].repeat(3),opening+1);
   const sources=[
    {kind:'as-code-opens',start:opening+40,step:155},
    {kind:'long-code',start:Math.max(opening+3000,closing-12000),step:163},
    {kind:'inside-code',start:Math.max(opening+3000,closing-13000),step:163}
   ];
   for(const {kind,start,step} of sources){
    const history=transcript(0);
    history.messages.prompt.content=chat.history.messages[original.parentId].content;
    await page.evaluate(v=>window.__scrollAudit.seed(v),history);
    await page.evaluate(source=>window.__scrollAudit.chunk(source),full.slice(0,start));
    const viewportEl=page.locator('#messages-container');
    const pre=page.locator('#message-tail pre.code-scroll');
    await pre.waitFor();
    const box=await viewportEl.boundingBox();
    const inCode=kind==='inside-code';
    if(inCode){
     await page.mouse.move(box.x+18,box.y+box.height*.55);
     await page.mouse.wheel(0,2000);
     await page.waitForFunction(()=>{const {top,natural}=window.__scrollAudit.state();return Math.abs(top-natural)<=1;});
     const preBounds=await pre.boundingBox();
     await page.mouse.move(preBounds.x+36,Math.max(preBounds.y+75,box.y+30));
    }else await page.mouse.move(box.x+18,box.y+box.height*.55);
    const sample=async(mode)=>{
     await page.evaluate(()=>{
      window.__scrollWrites=[];window.__positionRepairs=[];window.__codeScrollFrames=[];
      const viewport=document.querySelector('#messages-container');
      const pre=document.querySelector('#message-tail pre.code-scroll');
      const preTop=()=>pre.getBoundingClientRect().top;
      const frame=()=>{
       const origin=preTop()+viewport.scrollTop;
       window.__codeScrollFrames.push({top:viewport.scrollTop,inner:pre.scrollTop,origin,height:pre.clientHeight,
        max:viewport.scrollHeight-viewport.clientHeight,width:pre.clientWidth,connected:pre.isConnected,text:pre.textContent.length});
       window.__codeScrollFrame=requestAnimationFrame(frame);
      }; frame();
     });
     await Promise.all([
      page.evaluate(async ({full,start,step})=>{
       for(let i=0;i<64;i++){
        await window.__scrollAudit.chunk(full.slice(0,start+i*step));
        await new Promise(r=>setTimeout(r,31));
       }
      },{full,start,step}),
      (async()=>{
       for(let i=0;i<24;i++){await page.mouse.wheel(0,mode==='fast'?910:52);await page.waitForTimeout(mode==='fast'?17:62);}
      })()
     ]);
     const capture=await page.evaluate(()=>{
      cancelAnimationFrame(window.__codeScrollFrame);
      return {frames:window.__codeScrollFrames,writes:window.__scrollWrites,repairs:window.__positionRepairs};
     });
     const rollbacks=capture.frames.flatMap((f,i,a)=>i&&f.top<a[i-1].top-1?[{before:a[i-1],after:f}]:[]);
     const reflows=capture.frames.flatMap((f,i,a)=>i&&Math.abs(f.origin-a[i-1].origin)>1?[{before:a[i-1],after:f}]:[]);
     const finding={kind,mode,viewport:viewport.width,rollbacks,reflows,writes:capture.writes,repairs:capture.repairs,
      first:capture.frames[0],last:capture.frames.at(-1)};
     results.push(finding);
     console.log('SAVED CODE SCROLL',JSON.stringify({kind,mode,viewport:viewport.width,rollbacks:rollbacks.length,
      reflows:reflows.length,writes:capture.writes.length,first:finding.first,last:finding.last}));
     if(process.env.SCROLL_ASSERT_SAVED){
      assert.equal(rollbacks.length,0);assert(capture.frames.every(f=>f.connected));
      assert(capture.frames.every((f,i,a)=>!i||f.inner>=a[i-1].inner-1),'The code must not scroll backwards either');
      assert.equal(capture.writes.filter(w=>w.stack.includes('preventMessagesBottomWheelJitter')).length,0,
       'The wheel must not jump straight to the real bottom');
      assert(finding.last.text>finding.first.text,'Content must grow through the test');
      if(inCode) assert(finding.last.inner>finding.first.inner+100,'Exercise the nested code scrollbar');
     }
    };
    await sample(kind==='as-code-opens'||kind==='inside-code'?'fast':'fine');
   }
   if(!process.env.SCROLL_NATIVE)await page.close();
   continue;
  }
  if(process.env.SCROLL_CODE_ONLY){
   results.push({kind:'active-code-chat-margin',viewport:viewport.width,phases:await testWheelInChatMargin(page)});
   await page.evaluate(v=>window.__scrollAudit.seed(v),transcript(12));
   const delimiter=viewport.width===390?'~~~':'```';
   const activeSource=delimiter+'js\n'+Array.from({length:120},(_,i)=>'const value'+i+' = '+i+';').join('\n');
   await page.evaluate(s=>window.__scrollAudit.chunk(s),activeSource);
   const activeCode=page.locator('#message-tail pre.code-scroll');
   await activeCode.waitFor();
   const followStart=await page.evaluate(()=>window.__scrollAudit.pendingCodeFollow());
   await page.waitForTimeout(135);
   assert.equal((await page.evaluate(()=>window.__scrollAudit.state())).top,followStart,
    'A queued code scroll cannot move the viewport once automatic following has stopped');
   await page.evaluate(v=>window.__scrollAudit.seed(v),transcript(12));
   await page.evaluate(s=>window.__scrollAudit.chunk(s),activeSource);
   const firstKeyword=activeCode.locator('code .hljs-keyword').first();
   await firstKeyword.waitFor({state:'attached'});
   const keywordColor=await firstKeyword.evaluate(el=>({keyword:getComputedStyle(el).color,plain:getComputedStyle(el.parentElement).color}));
   assert.notEqual(keywordColor.keyword,keywordColor.plain,'The open fence must already display syntax colors');
   await page.locator('#message-tail .copy-code-button').focus();
   await activeCode.hover();
   const exercise=async(input,source,gesture)=>{
    const samples=activeCode.evaluate(async (pre,source)=>{
     const viewport=pre.closest('#messages-container');
     const code=pre.querySelector('code'), originalKeyword=code.querySelector('.hljs-keyword');
     window.__scrollWrites=[];
     const frames=[];
     let frame;
     const sample=()=>{
      frames.push({inner:pre.scrollTop,outer:viewport.scrollTop,length:pre.textContent.length,
       stable:pre.isConnected&&code.isConnected&&originalKeyword===code.querySelector('.hljs-keyword')});
      frame=requestAnimationFrame(sample);
     };
     sample();
     try{
      for(let i=0;i<32;i++){
       source+=i===8?'\nconst example = "```";':'\n// next '+i;
       await window.__scrollAudit.chunk(source);
       await new Promise(r=>setTimeout(r,24));
      }
      return {frames,source,writes:window.__scrollWrites};
     }finally{cancelAnimationFrame(frame);}
    },source);
    const [{frames,source:next,writes}]=await Promise.all([samples,gesture()]);
    const inner=input!=='PageUp';
    const key=inner?'inner':'outer', direction=input==='wheel-down'?1:-1;
    assert(frames.every(f=>f.stable),'active fence repainted or replaced its code subtree during scrolling');
    const moving=frames.filter((f,i)=>i && direction*(f[key]-frames[i-1][key])>0.5);
    assert(moving.length>=2 && moving.at(-1).length>moving[0].length,input+': code must grow during actual scrolling');
    assert(direction*(frames.at(-1)[key]-frames[0][key])>30,input+': reading position was not retained');
    if(inner){
     const reversedAt=frames.findIndex((f,i)=>i && direction*(f[key]-frames[i-1][key])<-1);
     assert(reversedAt<0,input+': reading position reversed between frames '+JSON.stringify(frames.slice(Math.max(0,reversedAt-2),reversedAt+2)));
     assert(frames.every(f=>Math.abs(f.outer-frames[0].outer)<=1),'inner wheel moved transcript');
     assert(Math.abs(frames.at(-1).inner-frames[0].inner-direction*6*64)<=1,input+': code moved farther than the gesture');
    }else assert.deepEqual(writes,[],'PageUp must remain native, without chat scroll corrections');
    results.push({kind:'active-code',input,viewport:viewport.width,start:frames[0][key],end:frames.at(-1)[key],movingFrames:moving.length});
    return next;
   };
   let continued=activeSource;
   for(const delta of [64,-64]){
    continued=await exercise(delta>0?'wheel-down':'wheel-up',continued,async()=>{
     for(let i=0;i<6;i++){await page.mouse.wheel(0,delta);await page.waitForTimeout(80);}
    });
   }
   continued=await exercise('PageUp',continued,async()=>{
    // Keep the two native smooth-scroll animations separate when measuring direction.
    await page.waitForTimeout(120);
    await page.keyboard.press('PageUp');
    await page.waitForTimeout(350);
    await page.keyboard.press('PageUp');
   });
   await activeCode.locator('code .hljs-comment').last().filter({hasText:'// next 31'}).waitFor({state:'attached'});
   if(process.env.SCROLL_SCREENSHOTS) await activeCode.screenshot({path:`logs/active-code-color-${viewport.width}.png`});
   const viewportBeforeClose=await activeCode.evaluate(pre=>{
    window.__activeFenceViewport=pre;
    return pre.scrollTop;
   });
   await page.evaluate(s=>window.__scrollAudit.chunk(s),continued+'\n'+delimiter);
   await activeCode.locator('code .hljs-keyword').first().waitFor({state:'attached'});
   assert(await activeCode.evaluate((pre,top)=>window.__activeFenceViewport===pre&&Math.abs(pre.scrollTop-top)<1,viewportBeforeClose),
    'closing the fence changed scroll position or recreated the scroll viewport');
   await page.evaluate(()=>window.__scrollAudit.finish());
   for(const input of ['keyboard','scrollbar']){
    const source='```js\nconst url = "'+'long-path/'.repeat(100)+'";\n```\n\n'+'Following paragraph.\n\n'.repeat(100)+'```js\n// Streaming';
    await page.evaluate(v=>window.__scrollAudit.seed(v),transcript(0));
    await page.evaluate(s=>window.__scrollAudit.chunk(s),source);
    await page.locator('#message-tail pre.code-scroll').nth(1).waitFor({state:'attached'});
    await page.locator('#message-tail .code-shell button').first().focus();
    const before=await page.evaluate(()=>window.__scrollAudit.state());
    await page.evaluate(()=>{window.__scrollWrites=[];});
    const stream=page.evaluate(async s=>{for(let i=0;i<24;i++){s+='\nconst n'+i+' = '+i+';';await window.__scrollAudit.chunk(s);await new Promise(r=>setTimeout(r,20));}},source);
    if(input==='keyboard')await page.keyboard.press('PageDown');
    else {
     const v=page.locator('#messages-container');
     const {x,y}=await v.evaluate(e=>{const b=e.getBoundingClientRect();return {x:b.right-4,y:b.top+(e.scrollTop+e.clientHeight/2)*e.clientHeight/e.scrollHeight};});
     await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x,y+90,{steps:6});await page.mouse.up();
    }
    await stream;
    const after=await page.evaluate(()=>window.__scrollAudit.state());
    const writes=await page.evaluate(()=>window.__scrollWrites);
    results.push({input,viewport:viewport.width,before,after,writes});
    console.log(JSON.stringify({input,viewport:viewport.width,before:before.top,after:after.top,writes:writes.map(w=>[w.from,w.to])}));
    assert(after.top>before.top+20 && !writes.length, input+' should move the transcript without rollback');
   }
   await page.evaluate(v=>window.__scrollAudit.seed(v),transcript(0));
   const fence='```js\n'+Array.from({length:48},(_,i)=>'const v'+i+' = '+i+';').join('\n');
   await page.evaluate(s=>window.__scrollAudit.chunk(s),fence);
   const code=page.locator('#message-tail .code-scroll');await code.waitFor();
   const point=await code.evaluate(e=>{const c=e.getBoundingClientRect(),v=document.querySelector('#messages-container').getBoundingClientRect();return {x:c.left+c.width/2,y:(Math.max(c.top,v.top)+Math.min(c.bottom,v.bottom))/2};});
   await page.mouse.move(point.x,point.y);
   const reading=()=>page.evaluate(()=>window.__scrollAudit.state());
   const initial=await reading();
   const append=page.evaluate(async s=>{for(let i=0;i<20;i++){s+='\n// streamed line '+i;await window.__scrollAudit.chunk(s);await new Promise(r=>setTimeout(r,18));}},fence);
   let innerTop=0;
   for(let i=0;i<4;i++){await page.mouse.wheel(0,70);await page.waitForTimeout(70);const next=await code.evaluate(e=>e.scrollTop);assert(next>=innerTop,'streaming fence rewound the inner scroll');innerTop=next;}
   await append;assert(innerTop>0,'manual wheel must move inside a growing code fence');
   const source=fence+Array.from({length:20},(_,i)=>'\n// streamed line '+i).join('')+'\n```\n\n'+'Following paragraph.\n\n'.repeat(100);
   await page.evaluate(s=>window.__scrollAudit.chunk(s),source);
   for(let n=0;n<16;n++){
    if(await code.evaluate(e=>e.scrollHeight-e.clientHeight-e.scrollTop<=1))break;
    await page.mouse.wheel(0,100);await page.waitForTimeout(90);
   }
   assert(await code.evaluate(e=>e.scrollTop>0&&e.scrollHeight-e.clientHeight-e.scrollTop<=1),'wheel must reach the bottom of the nested code');
   assert(Math.abs((await reading()).top-initial.top)<=1,'inner code scrolling moved transcript');
   const stream=page.evaluate(async s=>{window.__scrollWrites=[];for(let i=0;i<25;i++){s+=' more';await window.__scrollAudit.chunk(s);await new Promise(r=>setTimeout(r,16));}},source);
   await page.mouse.wheel(0,100);await stream;await page.waitForTimeout(120);
   const down=await reading();
   assert(down.moved&&down.top>initial.top+20,'wheel at code boundary must scroll the transcript during streaming: '+JSON.stringify({initial,down}));
   assert.deepEqual(await page.evaluate(()=>window.__scrollWrites),[],'a layout observer rewound downward scrolling');
   await page.mouse.wheel(0,-80);await page.waitForTimeout(100);
   await page.evaluate(()=>window.__scrollAudit.finish());
   if(touchCodeTest){
    await page.evaluate(v=>window.__scrollAudit.seed(v),transcript(0));
    await page.evaluate(s=>window.__scrollAudit.chunk(s),source);
    await code.waitFor();
    const cdp=await page.context().newCDPSession(page);
    const swipe=async()=>{
     const {x,y}=await code.evaluate(e=>{
      const b=e.getBoundingClientRect();
      return {x:b.x+b.width/2,y:b.top+b.height*0.7};
     });
     await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x,y}]});
     for(let i=1;i<=8;i++){
      await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x,y:y-i*12}]});
      await page.waitForTimeout(16);
     }
     await page.waitForTimeout(120);
     await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    };
    const before=await reading();
    await page.evaluate(()=>{window.__scrollWrites=[];});
    const streamDuringSwipe=source=>page.evaluate(async s=>{
     for(let i=0;i<30;i++){s+=' next';await window.__scrollAudit.chunk(s);await new Promise(r=>setTimeout(r,24));}
     return s;
    },source);
    const [touchSource]=await Promise.all([streamDuringSwipe(source),swipe()]);
    const inner=await code.evaluate(e=>e.scrollTop);
    assert(inner>0 && Math.abs((await reading()).top-before.top)<=1,'touch inside code must move only the block');
    // Start a fresh touch sequence at the bottom so the browser can chain to the transcript.
    await code.evaluate(e=>{e.scrollTop=e.scrollHeight;});
    await Promise.all([streamDuringSwipe(touchSource),swipe()]);
    const after=await reading();
    assert(after.top>before.top+20,'touch at code boundary must move the transcript');
    assert.deepEqual(await page.evaluate(()=>window.__scrollWrites),[],'streaming rewound a touch gesture');
    results.push({kind:'touch-code',viewport:viewport.width,inner,before,after});
    await cdp.detach();
    await page.evaluate(()=>window.__scrollAudit.finish());
   }
   const fixture=transcript(0);Object.assign(fixture.messages.tail,{content:'',error:{content:'Test failure: invalid input'},done:true});
   await page.evaluate(v=>window.__scrollAudit.seed(v),fixture);
   const notice=page.locator('#message-tail p[role=status]').filter({hasText:'Test failure: invalid input'});
   await notice.waitFor({timeout:4000});
   const appearance=e=>{const s=getComputedStyle(e);return [s.backgroundColor,s.borderTopWidth,s.paddingTop,s.paddingLeft,s.fontSize,s.color,!!e.querySelector('svg')];};
   const errorStyle=await notice.evaluate(appearance);
   delete fixture.messages.tail.error;fixture.messages.tail.finish_reason='context_limit';
   await page.evaluate(v=>window.__scrollAudit.seed(v),fixture);
   const tokenWarning=page.locator('#message-tail p[role=status]');
   assert.deepEqual(errorStyle,await tokenWarning.evaluate(appearance),'error styling should match the token warning');
   results.push({viewport:viewport.width,kind:'manual-code-wheel-and-error',initial,down});
   assert.deepEqual(errors,[]);await page.close();continue;
  }
  if(process.env.SCROLL_STOP_ONLY){
   await page.route('**/api/tasks/stop/fixture',async r=>{await new Promise(resolve=>setTimeout(resolve,250));await r.fulfill({json:{}});});
   for(const count of [0,8]){
    await page.evaluate(v=>window.__scrollAudit.seed(v),transcript(count));
    await page.evaluate(text=>window.__scrollAudit.chunk(text),Array.from({length:28},(_,i)=>'Paragraph '+i+'. '+ 'A continuing response. '.repeat(8)).join('\n\n'));
    await page.waitForTimeout(200);
    await page.evaluate(()=>window.__scrollAudit.enableAutoScroll());
    const before=await page.evaluate(()=>{const v=document.querySelector('#messages-container');window.__stopFrames=[];const sample=()=>{if(!window.__stopFrames)return;window.__stopFrames.push(v.scrollTop);requestAnimationFrame(sample);};requestAnimationFrame(sample);return v.scrollTop;});
    const reply=page.waitForResponse(r=>r.url().endsWith('/api/tasks/stop/fixture'));
    await page.locator('#send-message-button[type="button"]').click();
    await reply;await page.waitForTimeout(150);
    const frames=await page.evaluate(()=>{const data=window.__stopFrames;window.__stopFrames=null;return data;});
    assert(frames.length>5);
    assert(Math.max(...frames.map(y=>Math.abs(y-before)))<=1,JSON.stringify({viewport:viewport.width,count,before,frames}));
    results.push({viewport:viewport.width,count,kind:'stop',before,frames});
   }
   assert.deepEqual(errors,[]);
   if(!process.env.SCROLL_NATIVE)await page.close();
   continue;
  }
  for(const count of process.env.SCROLL_MEDIA_ONLY||process.env.SCROLL_FAST_ONLY?[]:[0,8,120]){
   await page.evaluate(v=>window.__scrollAudit.seed(v),transcript(count));await page.waitForTimeout(250);
   await page.evaluate(()=>window.__scrollAudit.chunk('First paragraph.\n\nNew text.'));await page.waitForTimeout(150);
   const v=page.locator('#messages-container'),box=await v.boundingBox();await page.mouse.move(box.x+box.width/2,box.y+box.height/2);
   const before=await page.evaluate(()=>window.__scrollAudit.state());
   for(let i=0;i<4;i++){await page.mouse.wheel(0,100);await page.waitForTimeout(70);}
   const after=await page.evaluate(()=>window.__scrollAudit.state());
   results.push({viewport:viewport.width,count,kind:'initial',before,after});
   if(process.env.SCROLL_ASSERT)assert(Math.abs(after.top-before.top)<=0.5,'Scrolled into generation filler before overflow');
   assert.equal(after.scrollbarHidden,count===0,'Scrollbar should reflect real content, not reserved space');
   await page.evaluate(()=>window.__scrollAudit.finish());await page.waitForTimeout(200);
   const idle=await page.evaluate(()=>window.__scrollAudit.state());await page.mouse.wheel(0,-12);await page.waitForTimeout(100);const idleUp=await page.evaluate(()=>window.__scrollAudit.state());await page.mouse.wheel(0,100);await page.waitForTimeout(100);const idleDown=await page.evaluate(()=>window.__scrollAudit.state());
   results.push({viewport:viewport.width,count,kind:'short-spacer',idle,idleUp,idleDown});
   if(process.env.SCROLL_ASSERT){assert(idle.spacer-idleUp.spacer>0&&idle.spacer-idleUp.spacer<=13,'Upward scroll removed more than its distance');assert(Math.abs(idleDown.spacer-idleUp.spacer)<=0.5,'Downward scroll swallowed the spacer');}
   await page.evaluate(v=>window.__scrollAudit.seed(v),transcript(count));await page.waitForTimeout(200);
   const anchor=await page.evaluate(()=>window.__scrollAudit.state());await page.evaluate(()=>window.__scrollAudit.overshoot());const excess=await page.evaluate(()=>window.__scrollAudit.state());await page.mouse.wheel(0,100);await page.waitForTimeout(100);const recovered=await page.evaluate(()=>window.__scrollAudit.state());
   assert(excess.top>anchor.top+1,'Overshoot fixture did not move beyond the anchor');assert(recovered.top<=Math.max(anchor.anchor,anchor.natural)+0.5,'Existing excess was not clamped');results.push({viewport:viewport.width,count,kind:'existing-excess',anchor,excess,recovered});
   await page.evaluate(v=>window.__scrollAudit.seed(v),transcript(count));await page.waitForTimeout(200);
   await page.evaluate(()=>{window.__positionRepairs=[];window.__scrollFrames=[];window.__scrollEnds=performance.now()+7000;const sample=()=>{const v=document.querySelector('#messages-container'),p=document.querySelector('#message-tail p:last-of-type');if(p)window.__scrollFrames.push({top:v.scrollTop,y:p.getBoundingClientRect().top,text:p.textContent,last:window.__scrollAudit.state().last,hidden:v.classList.contains('reasoning-layout-no-scroll')});if(performance.now()<window.__scrollEnds)requestAnimationFrame(sample);};sample();});
   let text='First paragraph.';
   for(let i=0;i<24;i++){text+='\n\nParagraph '+i+'. '+'Stable words in a streamed response. '.repeat(7);await page.evaluate(text=>window.__scrollAudit.chunk(text),text);await page.mouse.wheel(0,200);await page.waitForTimeout(65);}
   await page.waitForTimeout(220);
   const long=await page.evaluate(()=>window.__scrollAudit.state());
   for(let i=0;i<10;i++){await page.mouse.wheel(0,180);await page.waitForTimeout(25);}
   const settled=await page.evaluate(()=>window.__scrollAudit.state());
   assert(!settled.scrollbarHidden,'Long content lost its scrollbar');
   const frames=await page.evaluate(()=>{window.__scrollEnds=0;return window.__scrollFrames;});
   const reversals=frames.filter((f,i)=>i&&f.top<frames[i-1].top-1&&f.text===frames[i-1].text);
   const firstVisible=frames.findIndex(f=>!f.hidden);
   if(process.env.SCROLL_ASSERT){assert(firstVisible>=0,'Scrollbar never appeared for long content');assert(frames.slice(firstVisible).every(f=>!f.hidden),'Scrollbar blinked during append-only streaming');}
   results.push({viewport:viewport.width,count,kind:'growing',long,settled,reversals,frames,repairs:await page.evaluate(()=>window.__positionRepairs)});
   if(process.env.SCROLL_ASSERT)assert.equal(reversals.length,0,'Scroll was rolled back while scrolling down');
   await page.evaluate(()=>{window.__fadeResets=[];});
   const burst=page.evaluate(async text=>{for(let i=0;i<100;i++){text+=(i%20===0?'\n\n':'')+[' more',' text',' with',' *emphasis',' and',' detail*',' in',' a',' growing',' paragraph.'][i%10];await window.__scrollAudit.chunk(text);await new Promise(r=>setTimeout(r,25));}},text);
   for(let i=0;i<100;i++){await page.mouse.wheel(0,140);await page.waitForTimeout(12);}
   await burst;await page.waitForTimeout(250);
   results.push({viewport:viewport.width,count,kind:'burst',resets:await page.evaluate(()=>window.__fadeResets),repairs:await page.evaluate(()=>window.__positionRepairs)});
   await page.evaluate(()=>window.__scrollAudit.finish());await page.waitForTimeout(250);
   const completed=await page.evaluate(()=>window.__scrollAudit.state());await page.mouse.wheel(0,-12);await page.waitForTimeout(120);const up=await page.evaluate(()=>window.__scrollAudit.state());await page.mouse.wheel(0,12);await page.waitForTimeout(120);const down=await page.evaluate(()=>window.__scrollAudit.state());
   results.push({viewport:viewport.width,count,kind:'completed',completed,up,down});
   await page.screenshot({path:'logs/stream-scroll-'+viewport.width+'-'+count+'.png'});
  }
  if(!process.env.SCROLL_MEDIA_ONLY){
  await page.evaluate(v=>window.__scrollAudit.seed(v),transcript(8));await page.evaluate(()=>window.__scrollAudit.chunk('```python\n'+Array.from({length:70},(_,i)=>'print('+i+')').join('\n')+'\n```'));await page.waitForTimeout(250);
  const code=page.locator('#message-tail .code-scroll');await code.hover();const outerBefore=await page.evaluate(()=>window.__scrollAudit.state());await page.mouse.wheel(0,100);await page.waitForTimeout(150);const inner=await code.evaluate(e=>e.scrollTop),outerAfter=await page.evaluate(()=>window.__scrollAudit.state());assert(inner>0,'Nested code scrolling was blocked');assert(Math.abs(outerAfter.top-outerBefore.top)<=0.5,'Nested code scrolled the transcript');
  results.push({viewport:viewport.width,kind:'nested-code',inner,outerBefore,outerAfter});
  }
  if(process.env.SCROLL_SHRINK_ONLY)for(const count of [0,8]){
   await page.evaluate(v=>window.__scrollAudit.seed(v),transcript(count));
   const reference='reference-to-the-complete-guide-to-the-old-library';
   const source=Array.from({length:18},(_,i)=>'Paragraph '+i+'. Read [the guide]['+reference+'] for the complete details about the library and its history.').join('\n\n');
   await page.evaluate(text=>window.__scrollAudit.chunk(text),source);await page.waitForTimeout(300);
   const v=page.locator('#messages-container'),box=await v.boundingBox();await page.mouse.move(box.x+12,box.y+box.height/2);await page.mouse.wheel(0,100000);await page.waitForTimeout(100);
   const before=await page.evaluate(()=>window.__scrollAudit.state());
   await page.evaluate(text=>window.__scrollAudit.chunk(text),source+'\n\n['+reference+']: https://example.com/library\n');await page.waitForTimeout(300);
   const reformatted=await page.evaluate(()=>window.__scrollAudit.state());
   for(let i=0;i<5;i++){await page.mouse.wheel(0,100);await page.waitForTimeout(30);}
   const after=await page.evaluate(()=>window.__scrollAudit.state());
   results.push({viewport:viewport.width,count,kind:'forward-reference-shrink',before,reformatted,after});
   console.log(JSON.stringify(results.at(-1)));
   if(process.env.SCROLL_ASSERT_SHRINK)assert(after.top>=reformatted.top-0.5,'Downward wheel rolled back a preserved position after Markdown shrink');
   await page.mouse.wheel(0,-12);await page.waitForTimeout(100);
   const up=await page.evaluate(()=>window.__scrollAudit.state());
   await page.mouse.wheel(0,100);await page.waitForTimeout(100);
   const down=await page.evaluate(()=>window.__scrollAudit.state());
   if(process.env.SCROLL_ASSERT_SHRINK){
    assert(after.spacer-up.spacer>0&&after.spacer-up.spacer<=13,'Upward scroll must still consume only its spacer distance');
    assert(down.top<=up.max+1,'Downward scroll recreated consumed spacer');
    assert.equal(down.spacer,up.spacer,'Downward scroll changed the preserved spacer');
   }
   results.push({viewport:viewport.width,count,kind:'preserved-spacer-consumption',up,down});
   await page.evaluate(text=>window.__scrollAudit.chunk(text),source+'\n\n['+reference+']: https://example.com/library\n\n'+('New content continues growing normally. '.repeat(150)));await page.waitForTimeout(300);
   await page.mouse.wheel(0,100);await page.waitForTimeout(100);
   const regrown=await page.evaluate(()=>window.__scrollAudit.state());
   if(process.env.SCROLL_ASSERT_SHRINK)assert(regrown.top>down.top,'The protected limit must not freeze scrolling as content grows again');
   results.push({viewport:viewport.width,count,kind:'regrown-after-shrink',regrown});
   await page.evaluate(()=>window.__scrollAudit.finish());
  }
  if(process.env.SCROLL_FAST_ONLY&&!process.env.SCROLL_SHRINK_ONLY)for(const count of process.env.SCROLL_SOAK?[0,8,120,0,8,120,0,8,120]:[8,120]){
   const fixture=transcript(count);
   for(const message of Object.values(fixture.messages))if(message.id.startsWith('old-')&&message.role==='assistant')message.content+='\n\n| Item | Value |\n| --- | --- |\n| First | Second |\n\n```js\n'+('const value = 1;\n'.repeat(40))+'```';
   await page.evaluate(v=>window.__scrollAudit.seed(v),fixture);await page.waitForTimeout(250);
   const box=await page.locator('#messages-container').boundingBox();
   const mouseX=process.env.SCROLL_REVISIT?box.x+12:box.x+box.width/2;
   await page.mouse.move(mouseX,box.y+box.height/2);
   if(native)native.stdin.write(JSON.stringify({type:'move',x:mouseX,y:box.y+box.height/2})+'\n');
   if(process.env.SCROLL_REVISIT){
    for(let i=0;i<8;i++){await page.mouse.wheel(0,-1200);await page.waitForTimeout(60);}
    await page.waitForTimeout(250);
   }
   await page.evaluate(()=>{window.__positionRepairs=[];window.__scrollWrites=[];window.__fastFrames=[];window.__sampling=true;const sample=()=>{const v=document.querySelector('#messages-container'),p=document.querySelector('#message-prompt');window.__fastFrames.push({at:performance.now(),top:v.scrollTop,last:window.__scrollAudit.state().last,promptTop:p?p.getBoundingClientRect().top+v.scrollTop:null});if(window.__sampling)requestAnimationFrame(sample);};sample();});
   const replay=process.env.SCROLL_REPLAY?(await(await fetch('http://localhost:8080/api/v1/chats/f65f45de-0c88-4e85-a18d-961ce5190f32')).json()).chat.history.messages['8b08c3fb-09f0-4572-91e7-e1ed9fe79fa6'].content:null;
   const burst=page.evaluate(async(replay)=>{
    let text='First paragraph.';
    if(replay){for(let end=16;end<replay.length+16;end+=16){await window.__scrollAudit.chunk(replay.slice(0,end));await new Promise(r=>setTimeout(r,12));}}
    else for(let i=0;i<160;i++){text+='\n\nParagraph '+i+'. '+'Stable streaming content. '.repeat(12);await window.__scrollAudit.chunk(text);await new Promise(r=>setTimeout(r,12));}
   },replay);
   if(process.env.SCROLL_TOUCH){
    const cdp=await page.context().newCDPSession(page);
    for(let i=0;i<12;i++)await cdp.send('Input.synthesizeScrollGesture',{x:mouseX,y:box.y+box.height/2,yDistance:-1500,speed:6000,gestureSourceType:'touch'});
   }else for(let i=0;i<(native?900:110);i++){
    const delta=process.env.SCROLL_SOAK?(i%25<3?-100:100):Number(process.env.SCROLL_DELTA??1600);
    if(native)native.stdin.write(JSON.stringify({type:'wheel',delta:-Number(process.env.SCROLL_DELTA??960)})+'\n');else await page.mouse.wheel(0,delta);
    await page.waitForTimeout(process.env.SCROLL_SOAK&&i%25===24?80:4);
   }
   await burst;await page.waitForTimeout(200);
   const data=await page.evaluate(()=>{window.__sampling=false;return {frames:window.__fastFrames,repairs:window.__positionRepairs,writes:window.__scrollWrites,state:window.__scrollAudit.state()};});
   const rollbacks=data.repairs.filter(r=>r.from>r.to+0.5);
   results.push({viewport:viewport.width,count,kind:'fast-burst',rollbacks,...data});
   await fs.writeFile('logs/fast-scroll-partial.json',JSON.stringify(results,null,2));
   if(process.env.SCROLL_ASSERT_FAST)assert.equal(rollbacks.length,0,'Content rolled back during fast downward wheel');
   await page.evaluate(()=>window.__scrollAudit.finish());
  }
  for(const media of process.env.SCROLL_FAST_ONLY?[]:['stable_diffusion','video_generation'])for(const lines of [1,3,35]){
   await page.evaluate(({value,media})=>window.__scrollAudit.seed(value,media),{value:transcript(8),media});await page.waitForTimeout(250);
   await page.locator('#chat-input').fill(Array.from({length:lines},(_,i)=>'Line '+i).join('\n'));await page.waitForTimeout(400);
   await page.locator('#messages-container').evaluate(e=>{e.scrollTop=e.scrollHeight;});await page.waitForTimeout(150);
   const before=await page.evaluate(()=>window.__scrollAudit.state());const box=await page.locator('#messages-container').boundingBox();await page.mouse.move(box.x+box.width/2,box.y+box.height/2);
   for(let i=0;i<5;i++){await page.mouse.wheel(0,100);await page.waitForTimeout(30);}
   const after=await page.evaluate(()=>window.__scrollAudit.state());assert(Math.abs(before.top-after.top)<=0.5,'Media bottom moved under repeated wheel');assert.equal(before.spacer,after.spacer,'Media wheel removed reserved space');
   results.push({viewport:viewport.width,kind:'media',media,lines,before,after});
  }
  assert.deepEqual(errors,[]);await page.close();
 }
 await fs.writeFile(process.env.SCROLL_RESULT??'logs/stream-scroll-results.json',JSON.stringify(results,null,2));
 console.log(JSON.stringify(results.map(({frames,...rest})=>rest),null,2));
}finally{if(native&&native.exitCode===null){native.stdin.write('{"type":"quit"}\n');native.stdin.end();await new Promise(r=>native.on('exit',r));}await browser?.close();host?.kill();await server?.close();}
