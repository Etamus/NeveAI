import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';

const runner=new URL('../run.mjs',import.meta.url);
const start={type:'start',filename:'labels.json',source:'"speling"',prompt:'Fix spelling.',model:'fixture',lang:'pt-BR',
  language:'json',contextWindow:1024,maxTokens:4096};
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
test('1024: full Qwen ID, 175051-byte CRLF file and retry fit without counting transport metadata',{timeout:10000},async t=>{
  const w=worker(t),filename='placar-grande.js',error='Uncaught ReferenceError: totalPionts is not defined';
  const model='local/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002';
  const tail='const totalPoints = 4;\r\nconsole.log(totalPionts);\r\n';
  const source='/* untouched context */\r\n'.repeat(7000)+tail;
  assert.equal(Buffer.byteLength(source),175051);
  w.send({...start,filename,model,source,prompt:JSON.stringify({artifact:filename,error},null,2),language:'javascript',maxTokens:65536});
  for(let n=0;n<2;n++){
    const m=await w.next();assert.equal(m.type,'inference',m.reason);
    assert.equal(m.body.model,model);assert.equal(m.body.tools,undefined);assert.equal(m.body.max_tokens,384);
    const p=JSON.parse(m.body.messages[1].content);
    assert.equal(p.error,error);assert.equal(p.request,undefined);assert.equal(p.source,undefined);
    assert.ok(p.excerpt.endsWith(tail));assert.equal(source.slice(p.offset),p.excerpt);
    assert.equal(Boolean(p.feedback),n===1);
    w.send(completion(m.id,n?'{"edits":[["totalPionts","totalPoints"]]}':'{"edits":[]}'));
  }
  const result=await w.next();assert.equal(result.ok,true,result.reason);
  assert.ok(result.source===source.replace('totalPionts','totalPoints'));
  assert.equal((await w.closed)[0],0);
});
test('real NDJSON round trip at 1024, strictly one final source and clean exit',{timeout:10000},async t=>{
  const w=worker(t);w.send(start);const i=await w.next();
  assert.equal(i.type,'inference');assert.equal(i.body.tools,undefined);
  w.send(completion(i.id,'{"edits":[["speling","spelling"]]}'));
  const review=await w.next();assert.equal(review.type,'inference');
  w.send(completion(review.id,'{"fixed":true,"before":"speling","after":"spelling"}'));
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
  w.send(completion(first.id,'{"edits":[]}'));const second=await w.next();assert.notEqual(second.id,first.id);
  await minutes(29);const m=await w.next();assert.equal(m.ok,false);assert.match(m.reason,/45 minutos/);
});
