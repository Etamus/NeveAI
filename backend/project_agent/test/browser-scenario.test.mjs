import test from 'node:test';
import assert from 'node:assert/strict';
import {scenarioCopy,scenarioFunctions} from '../browser-scenario.mjs';
import {runBrowserCheck} from '../browser-check.mjs';

const html='<button id="open">Open</button><output>ready</output><script>(()=>{function finish(){document.querySelector("output").textContent="finished"} function withArg(n){} function duplicate(){} })();</script><script>function duplicate(){}</script>';
test('isolated scenario exposes only unique local declarations, never a caller-supplied expression',()=>{
  assert.deepEqual([...scenarioFunctions(html).keys()],['finish']);
  for(const [call,after] of [['unknown','#open'],['finish()','#open'],['finish','x);'],['duplicate','#open'],['withArg','#open']])
    assert.throws(()=>scenarioCopy(html,{after,call}));
});
test('a real UI click exercises a local transition in the test copy only',{skip:process.platform!=='win32'||process.arch!=='x64'},async()=>{
  const copy=scenarioCopy(html,{call:'finish',after:'#open'});
  for(const [input,expected] of [[html,'ready'],[copy,'finished']]){
    const r=await runBrowserCheck(input,{checks:[{action:'click',selector:'#open'},{assert:'text',selector:'output',value:expected}]});
    assert.equal(r.status,'passed',[r.reason,...r.failedChecks,...r.errors].join('; '));
  }
});
