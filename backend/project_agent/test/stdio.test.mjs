import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';

const runner=new URL('../run.mjs',import.meta.url);
const start={type:'start',filename:'labels.json',source:'"speling"',mode:'edit',instruction:'Fix spelling.',model:'local/fixture',lang:'pt-BR',
  language:'json',contextWindow:8192,maxTokens:16384};
function worker(t,mockClock=false) {
  const harness="import {mock} from 'node:test';mock.timers.enable({apis:['setTimeout']});"+
    "process.on('message',ms=>{mock.timers.tick(ms);process.send('advanced')});await import("+JSON.stringify(runner.href)+");";
  const child=spawn(process.execPath,mockClock?['--input-type=module','-e',harness]:[fileURLToPath(runner)],
    {stdio:mockClock?['pipe','pipe','pipe','ipc']:'pipe',windowsHide:true});
  t.after(()=>child.kill());
  const closed=once(child,'exit'), iter=createInterface({input:child.stdout})[Symbol.asyncIterator](), steps=[];
  return {child,steps,closed,send:m=>child.stdin.write(JSON.stringify(m)+'\n'),
    next:async()=>{
      for(;;){const item=await iter.next();assert.equal(item.done,false);
        const m=JSON.parse(item.value);if(m.type!=='step')return m;
        steps.push(m.text);assert.doesNotMatch(m.text,/speling|project|projeto/i);}
    }};
}
const completion=(id,content)=>({type:'completion',id,body:{choices:[{finish_reason:'stop',message:{content}}]}});
const useTool=(id,name,args)=>({type:'completion',id,body:{choices:[{finish_reason:'tool_calls',message:{
  tool_calls:[{id:'call'+id,type:'function',function:{name,arguments:JSON.stringify(args)}}]
}}]}});
test('real NDJSON round trip publishes one exact edit and exits',{timeout:10000},async t=>{
  const w=worker(t);w.send(start);const i=await w.next();
  assert.equal(i.type,'inference');
  assert.ok(i.body.tools.some(tool=>tool.function.name==='patch'));
  w.send(useTool(i.id,'patch',{edits:[{old:'speling',replacement:'spelling'}]}));
  assert.deepEqual(await w.next(),{type:'result',ok:true,source:'"spelling"'});assert.ok(w.steps.length);
  assert.equal((await w.closed)[0],0);
});
test('active cancellation, wrong completion id, EOF and old packets publish no source',{timeout:10000},async t=>{
  for(const method of ['cancel','id','eof','legacy','utf8']){
    const w=worker(t);
    if(method==='legacy') w.send({type:'start',files:{},prompt:'make it',model:'fixture'});
    else if(method==='utf8')w.child.stdin.write(Buffer.from([0xff,10]));
    else {
      w.send(start);const i=await w.next();assert.equal(i.type,'inference');
      if(method==='eof')w.child.stdin.end();
      else w.send(method==='cancel'?{type:'cancel'}:completion(i.id+1,'{}'));
    }
    const m=await w.next();assert.deepEqual(Object.keys(m),['type','ok','reason']);assert.equal(m.ok,false);assert.ok(m.reason);
    assert.equal((await w.closed)[0],0);
  }
});
test('pending completions share one 45-minute task deadline',{timeout:10000},async t=>{
  const w=worker(t,true);
  async function minutes(n){const ack=once(w.child,'message');w.child.send(n*60000);await ack;}
  w.send(start);const first=await w.next();await minutes(16);
  w.send(useTool(first.id,'read_lines',{start:1,lines:1}));const second=await w.next();assert.notEqual(second.id,first.id);
  await minutes(29);const m=await w.next();assert.equal(m.ok,false);assert.match(m.reason,/45 minutos/);
});
