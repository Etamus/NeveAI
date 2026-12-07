// Incident replay. Only the temporary browser document is instrumented.
import assert from 'node:assert/strict';
import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {offlinePreview} from '../backend/project_agent/offline-preview.mjs';
import {runBrowserCheck} from '../backend/project_agent/browser-check.mjs';
const [dir,version,retrySelector='#btnResume']=process.argv.slice(2);
assert.ok(['original','jogo'].includes(version));
const source=await readFile(path.join(dir,version+'.html'),'utf8');
const diagnostic='Pointer lock cannot be acquired immediately after the user has exited the lock.';
const hook=`<script>
  const originalLock=Element.prototype.requestPointerLock;
  let denied=false, released=false, acquired=false;
  function status(value){document.getElementById('qa-status').textContent=value;}
  document.addEventListener('DOMContentLoaded',()=>{const el=document.createElement('output');el.id='qa-status';document.body.append(el);});
  Element.prototype.requestPointerLock=function(...args){
    if(released && !denied){denied=true;status('denied');return Promise.reject(new DOMException(${JSON.stringify(diagnostic)},'NotAllowedError'));}
    return originalLock.apply(this,args);
  };
  document.addEventListener('pointerlockchange',()=>{
    if(document.pointerLockElement){acquired=true;status(denied?'recovered':'locked');}
    else if(acquired){released=true;status('released');}
  });
</script>`;
const checks=[{selector:'#btnStart',action:'click'},{selector:'#qa-status',assert:'text',value:'locked'},
  {selector:'canvas',action:'press',value:'Escape'},{selector:'#qa-status',assert:'text',value:'released'},
  {selector:'#btnResume',action:'click'},{selector:'#qa-status',assert:'text',value:'denied'},
  {selector:retrySelector,action:'click'},{selector:'#qa-status',assert:'text',value:'recovered'},
  {selector:'#pause',assert:'hidden'}];
const off=offlinePreview(source.replace('<head>','<head>'+hook),{checks});
const result=await runBrowserCheck(off.html,off.options);
console.log(JSON.stringify({status:result.status,errors:result.errors,failed:result.failedChecks,actions:result.interactions},null,2));
assert.ok(result.screenshot,result.reason);
await writeFile(path.join(dir,version+'-pointer.png'),Buffer.from(result.screenshot.base64,'base64'));
if(version==='original')assert.ok(result.errors.some(e=>e.includes(diagnostic)));
else assert.equal(result.status,'passed');
