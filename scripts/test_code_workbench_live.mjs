// Opt-in local benchmark. Reads the saved chat without writing messages or files.
import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { DatabaseSync } from 'node:sqlite';
import { runWorkbench } from '../backend/project_agent/pi-workbench.mjs';
import { runBrowserCheck } from '../backend/project_agent/browser-check.mjs';
import { offlinePreview } from '../backend/project_agent/offline-preview.mjs';

const [port, chatId, mode='review'] = process.argv.slice(2);
assert.ok(['review','follow-up'].includes(mode));
assert.match(port ?? '', /^\d{4,5}$/);
assert.match(chatId ?? '', /^[a-f\d-]{36}$/i);
const base='http://127.0.0.1:'+port;
const signal=AbortSignal.timeout(12*60*1000);
const response=async (path,body)=>{
  const res=await fetch(base+path,{signal,...(body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{})});
  if(!res.ok) throw Error(path+' '+res.status+' '+(await res.text()).slice(0,300));
  return res.json();
};
const slots=await response('/slots');
assert.ok(slots.length && slots.every(s=>!s.is_processing),'Wait until the model is idle');
const model=(await response('/v1/models')).data[0].id;
assert.match(model,/Qwen4-35B-A3B-UD-IQ4_XS/);
const db=new DatabaseSync('backend/data/neve.db',{readOnly:true});
const history=JSON.parse(db.prepare('select chat from chat where id=?').get(chatId).chat).history;
db.close();
const messages=Object.values(history.messages);
const first=messages.find(m=>m.role==='user').content;
const code=messages.filter(m=>m.role==='assistant').flatMap(m=>[...String(m.content??'').matchAll(/^\x60\x60\x60html[^\n]*\n([\s\S]*?)^\x60\x60\x60/gmi)]).at(-1)?.[1];
assert.ok(first && code);
const calls=[];
const contextWindow=32768;
const request=async body=>{
  const opts={reasoning_effort:'low'};
  const {messages,tools,tool_choice}=body;
  const tmpl={messages,...(tools?{tools,tool_choice}:{}),chat_template_kwargs:opts,add_generation_prompt:true};
  const {prompt}=await response('/apply-template',tmpl);
  const count=(await response('/tokenize',{content:prompt,add_special:true,parse_special:true})).tokens.length;
  const max_tokens=Math.min(body.max_tokens,contextWindow-count-32);
  if(max_tokens<=0)throw Error('Context or task token limit reached.');
  const now=Date.now();
  const result=await response('/v1/chat/completions',{...body,model,cache_prompt:true,stream:false,
    chat_template_kwargs:opts,max_tokens});
  calls.push({usage:result.usage,timeMs:Date.now()-now,tools:result.choices[0]?.message?.tool_calls?.map(c=>
    mode==='follow-up' ? [c.function.name,c.function.arguments?.slice(0,320)] : c.function.name),
    finish:result.choices[0]?.finish_reason});
  console.log(JSON.stringify(calls.at(-1)));
  return result;
};
const followUp=mode==='follow-up';
const prior=followUp?messages.findLast(m=>m.role==='user' && m.artifact_edit?.mode==='edit'):null;
if(followUp)assert.ok(prior?.artifact_edit?.source,'Missing saved follow-up revision');
async function browserCheck(html,options) {
  const p=offlinePreview(html,{...options,optionalOfflineFonts:true});
  const result=await runBrowserCheck(p.html,p.options);
  console.log(JSON.stringify({status:result.status,errors:result.errors,failedChecks:result.failedChecks,interactions:result.interactions,
    reason:result.reason,capture:!!result.screenshotHash}));
  return result;
}
const result=await runWorkbench({model,source:followUp?prior.artifact_edit.source:code,filename:'index.html',lang:'pt-BR',contextWindow,maxTokens:131072,
  ...(followUp?{mode:'edit',instruction:prior.content,
    project_context:[{role:'user',text:first}]}:{mode:'review',instruction:first})},{
  request,signal,step:line=>console.log(line),
  browserCheck
});
console.log(JSON.stringify({ok:result.ok,reason:result.reason,bytes:Buffer.byteLength(result.source??''),calls:calls.length}));
assert.equal(result.ok,true);
if(followUp) await writeFile('logs/workbench-follow-up-tested.html',result.source);
if(!followUp) {
  const checks=[{selector:'#overlay-start',action:'click'},{selector:'#overlay-start',assert:'hidden'},
    {selector:'canvas',assert:'visible'},{selector:'body',action:'press',value:'w'}];
  const before=await browserCheck(code,{signal,checks});
  assert.equal(before.status,'failed');
  const after=await browserCheck(result.source,{signal,checks});
  assert.equal(after.status,'passed');
  assert.ok(after.screenshotHash);
}
