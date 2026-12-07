// Incident replay only. Test placements are injected into a disposable preview,
// never into the artifact or into the editor's prompt.
import assert from 'node:assert/strict';
import {readFile, writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {offlinePreview} from '../backend/project_agent/offline-preview.mjs';
import {runBrowserCheck} from '../backend/project_agent/browser-check.mjs';

const [dir,version]=process.argv.slice(2);
assert.ok(dir && ['original','jogo'].includes(version));
const source=await readFile(join(dir,version+'.html'),'utf8');
const end=source.lastIndexOf('})();');
assert.ok(end>0 && !source.slice(end+5).includes('<script'));
let failures=0;
for(const [name,x,z,height] of [['patio',6,16,2.5],['corredor',0,-18,2.5],['abismo',9,-116,-80]]){
  const pit=name==='abismo';
  const setup=`
    const probe=document.createElement('output'); probe.id='replay-result';document.body.appendChild(probe);
    document.getElementById('btnStart').addEventListener('click',()=>setTimeout(()=>{
      player.pos.set(${x},${height},${z});player.vel.set(0,0,0);player.onGround=false;
      dtG=1/60;
      for(let i=0;i<100 && player.alive && !player.onGround;i++)updatePlayer(dtG);
      probe.textContent=JSON.stringify({alive:player.alive,ground:player.onGround,hp:player.hp,y:player.pos.y});
      if(player.alive && player.onGround && player.hp>0 && Math.abs(player.pos.y)<0.1)probe.textContent='landed';
      if(!player.alive){
        const timer=setInterval(()=>{
          const death=getComputedStyle(document.getElementById('death')),fade=getComputedStyle(document.getElementById('fade'));
          if(state==='death' && death.display!=='none' && (Number(fade.opacity)<0.1 || Number(fade.zIndex)<Number(death.zIndex))){
            probe.textContent='retry visible';clearInterval(timer);
          }
        },60);
      }
    },300));
    document.getElementById('btnRetry').addEventListener('click',()=>{
      const timer=setInterval(()=>{
        const fade=getComputedStyle(document.getElementById('fade'));
        if(player.alive && player.hp>0 && state==='play' && getComputedStyle(document.getElementById('death')).display==='none' &&
          (Number(fade.opacity)<0.1 || fade.display==='none' || Number(fade.zIndex)<0)){
          probe.textContent='playing again';clearInterval(timer);
        }
      },60);
    });
  `;
  const checks=[{selector:'#btnStart',action:'click'},{selector:'#replay-result',assert:'text',
    value:pit?'retry visible':'landed',timeoutMs:4000}];
  if(pit)checks.push({selector:'#btnRetry',action:'click'},{selector:'#replay-result',assert:'text',value:'playing again',timeoutMs:4000},
    {selector:'#hud',assert:'visible'});
  const off=offlinePreview(source.slice(0,end)+setup+source.slice(end),{checks});
  const res=await runBrowserCheck(off.html,off.options);
  assert.ok(res.screenshot,res.reason);assert.deepEqual(res.errors,[]);
  assert.ok(res.interactions.includes('#1 click #btnStart'),'Replay never started the game');
  await writeFile(join(dir,version+'-'+name+'.png'),Buffer.from(res.screenshot.base64,'base64'));
  console.log(name,res.status,res.failedChecks);
  if(res.failedChecks.length)failures++;
}
// Later revisions can already fix some of the original three failures.
const expected=process.argv[4]===undefined?(version==='original'?3:0):Number(process.argv[4]);
assert.ok(Number.isInteger(expected) && expected>=0 && expected<=3);
assert.equal(failures,expected);
