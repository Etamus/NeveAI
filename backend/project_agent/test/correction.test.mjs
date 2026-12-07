import test from 'node:test';
import assert from 'node:assert/strict';
import {correctDocument} from '../correct-document.mjs';
import {formatOf,validateDocument} from '../static-check.mjs';


const base={type:'start',filename:'nota.js',source:'const error=1; console.log(eror);',prompt:'eror is not defined',model:'fixture',lang:'en',language:'text'};
const compact={...base,contextWindow:1024,maxTokens:4096};
const patch=(...edits)=>({content:JSON.stringify({edits})});
async function run(start,answer) {
  const bodies=[],steps=[];
  const r=await correctDocument(start,{step:s=>steps.push(s),request:async b=>{
    bodies.push(b);
    const {finish_reason='stop',...message}=await answer(b,bodies.length);
    return {choices:[{finish_reason,message}],usage:{total_tokens:160}};
  }});
  return {r,bodies,steps};
}
test('1024 context: full source, schema-free, no thinking, final change and preserved CRLF',async()=>{
  const source='const error=1;\r\nconsole.log(eror);\r\n// End.\r\n';
  const {r,bodies}=await run({...compact,source,maxTokens:1024},b=>{
    assert.equal(b.tools,undefined); assert.equal(b.chat_template_kwargs.enable_thinking,false);
    assert.equal(JSON.parse(b.messages[1].content).source,source);
    return patch(['console.log(eror);\n// End.','console.log(error);\n// End.']);
  });
  assert.deepEqual(r,{ok:true,source:source.replace('eror','error')}); assert.equal(bodies.length,1);
});
test('cannot fit a complete tiny-context target: fail before inference without leaking a prefix',async()=>{
  const {r,bodies}=await run({...compact,source:'// '+'abcdef'.repeat(400)},()=>assert.fail());
  assert.equal(bodies.length,0);assert.deepEqual(Object.keys(r),['ok','reason']);assert.match(r.reason,/complete document.*context/i);
});
test('compact batches are atomic, truncated completions never edit, third attempt can succeed',async()=>{
  const {r,bodies}=await run(compact,(b,i)=>{
    assert.equal(JSON.parse(b.messages[1].content).source,base.source);
    if(i===1)return patch(['error=1','error=2'],['not found','x']);
    if(i===2)return {...patch(['eror','partial']),finish_reason:'length'};
    return patch(['log(eror)','log(error)']);
  });
  assert.equal(bodies.length,3);assert.deepEqual(r,{ok:true,source:base.source.replace('eror','error')});
});
test('unsupported packets, empty documents/requests and binary data fail before inference',async()=>{
  for(const extra of [{source:''},{source:'  '},{source:'x\0y'},{filename:'../a'},
    {filename:'old.zip'},{files:{}},{checks:[]},{prompt:''},{source:'x'.repeat(4*1024*1024+1)}]){
    const {r,bodies}=await run({...compact,...extra},()=>assert.fail());
    assert.equal(bodies.length,0);assert.deepEqual(Object.keys(r),['ok','reason']);assert.equal(r.ok,false);
  }
});
test('syntax diagnostics reach a retry, invalid or unchanged documents never escape',async()=>{
  const s={...compact,filename:'state.json',source:'{"count": NaN}',prompt:'SyntaxError: Unexpected token N'};
  const {r}=await run(s,(b,i)=>{
    if(i===1)return patch(['NaN','undefined']);
    assert.match(b.messages[1].content,/Invalid JSON/);return patch(['NaN','2']);
  });
  assert.deepEqual(r,{ok:true,source:'{"count": 2}'});
  for(const [source,reply,reason] of [
    [s.source,()=>patch(['NaN','NaN']),/unchanged/],
    [s.source,()=>patch(['NaN','[']),/Invalid JSON/],
    ['{"count":1,"nested":{"count":1}}',()=>patch(['count','x']),/ambiguous/],
    [s.source,()=>({content:'bad'}),/JSON edit list/]
  ]){
    const out=await run({...s,source},reply);
    assert.equal(out.bodies.length,3);assert.deepEqual(Object.keys(out.r),['ok','reason']);assert.equal(out.r.ok,false);
    assert.match(out.r.reason,reason);
  }
});
test('actual reported token usage is charged before a correction can be published',async()=>{
  let calls=0;
  const r=await correctDocument({...compact,maxTokens:1024},{request:async()=>{
    calls++;
    return {choices:[{message:patch(['log(eror)','log(error)'])}],usage:{total_tokens:1025}};
  }});
  assert.equal(calls,1);assert.deepEqual(Object.keys(r),['ok','reason']);assert.match(r.reason,/global budget/);
});

test('a retry can reach shared declarations and uses without sending the full file',async()=>{
  const source='const queue=[];\n'+'// padding\n'.repeat(95)+'function add(n){ items.push(n); }\n' +
    '// elsewhere\n'.repeat(750)+'function list(){ return items.length; }\n';
  const fixed='const queue=[], items=[];';
  const task={...base,source,prompt:'items is not defined',contextWindow:8192,maxTokens:24000};
  const {r,bodies}=await run(task,(b,i)=>{
    const input=JSON.parse(b.messages[1].content);
    if(i===1){
      assert.ok(input.related_uses.join('\n').includes('return items.length'));
      assert.ok(!input.excerpt.includes('const queue='));
      return patch(['not in file','no-op']);
    }
    if(i===2){
      assert.ok(input.excerpt.includes('const queue=[];'));
      assert.ok(!input.excerpt.includes('function list'));
      return patch(['const queue=[];',fixed]);
    }
    return {content:JSON.stringify({fixed:true,before:'const queue=[];',after:fixed})};
  });
  assert.equal(r.source,source.replace('const queue=[];',fixed));
  assert.equal(bodies.length,3);
});
test('static checks parse only, never evaluate modules, handlers, external URLs or embedded scripts',async()=>{
  assert.equal(formatOf('a.json','text'),'json');
  assert.throws(()=>formatOf('note.txt','javascript'),/Unsupported web part extension/);
  await validateDocument('import "missing:fixture"; throw new Error("never run");','module');
  await validateDocument('<script src="https://example.invalid/x"></script><script>while(true){}</script>','html');
  await validateDocument('return module.exports;','commonjs');
  await validateDocument('<main>Hello</main>','jsx');
  await assert.rejects(validateDocument('/* eslint-disable */ const x = ;','js'),/JavaScript/);
  await assert.rejects(validateDocument('<script>let = ;</script>','html'),/JavaScript/);
  await assert.rejects(validateDocument('<style>a { !: }</style>','html'),/CSS/);
  await assert.rejects(validateDocument('<script type="application/json">{x}</script>','html'),/JSON/);
  await assert.rejects(validateDocument('arbitrary text and <markup','text'),/Unsupported web part format/);
});
