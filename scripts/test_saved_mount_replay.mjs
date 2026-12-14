// Local regression for the reported game. Not loaded by the app or the agent.
import assert from 'node:assert/strict';
import {readFile,writeFile} from 'node:fs/promises';
import {runBrowserCheck} from '../backend/project_agent/browser-check.mjs';
import {offlinePreview} from '../backend/project_agent/offline-preview.mjs';
import {stateProbe} from '../backend/project_agent/state-probe.mjs';

const [originalPath,fixedPath]=process.argv.slice(2);
assert.ok(originalPath,'Pass the original HTML; optionally pass a patched HTML');
const setup=[{path:'player.pos.x',value:9},{path:'player.pos.z',value:27.5}];
const assertions=[{path:'player.onHorse',op:'eq',value:true},{path:'player.group.visible',op:'eq',value:true},
  {path:'horse.group.matrixWorld.elements.14',op:'lte',value:27.95},
  {path:'player.group.matrixWorld.elements.12',op:'near',other:'horse.group.matrixWorld.elements.12',tolerance:0.5},
  {path:'player.group.matrixWorld.elements.14',op:'near',other:'horse.group.matrixWorld.elements.14',tolerance:0.5},
  {path:'player.group.matrixWorld.elements.13',op:'gte',value:0.65}];
const checks=[{selector:'#overlay-start',action:'click'},{selector:'#overlay-start',assert:'hidden'},
  {selector:'body',action:'press',value:'e'},{selector:'body',action:'hold',value:'w',durationMs:500},
  ...assertions.map((_,i)=>({selector:'#neve-state-check-'+i,assert:'value',value:'pass',timeoutMs:1200}))];
for(const [file,expected] of [[originalPath,'failed'],[fixedPath,'passed']]) {
  if(!file) continue;
  const source=await readFile(file,'utf8');
  const p=offlinePreview(stateProbe(source,setup,assertions),{checks,optionalOfflineFonts:true});
  const r=await runBrowserCheck(p.html,p.options);
  console.log(JSON.stringify({status:r.status,errors:r.errors,checks:r.failedChecks,interactions:r.interactions}));
  assert.deepEqual(r.errors,[]);
  assert.equal(r.status,expected);
  if(expected==='failed') {
    assert.ok(!r.failedChecks.some(s=>/^#[1-7] /.test(s)), 'The game must start, mount and move the horse before testing the rider.');
    assert.ok(r.failedChecks.some(s=>s.includes('#neve-state-check-5')), 'The player model stayed on the ground.');
  } else {
    assert.ok(r.screenshot);
    await writeFile('logs/workbench-mounted-verified.png',Buffer.from(r.screenshot.base64,'base64'));
    const dismount = [
      {path:'player.onHorse',op:'eq',value:false},
      {path:'player.group.visible',op:'eq',value:true},
      {path:'player.group.matrixWorld.elements.13',op:'lte',value:0.2}
    ];
    const after=offlinePreview(stateProbe(source,setup,dismount),{optionalOfflineFonts:true,checks:[
      ...checks.slice(0,4),{selector:'#prompt',assert:'text',value:'[E] Desmontar'},
      {selector:'body',action:'press',value:'e'},
      ...dismount.map((_,i)=>({selector:'#neve-state-check-'+i,assert:'value',value:'pass',timeoutMs:1400}))
    ]});
    const r2=await runBrowserCheck(after.html,after.options);
    assert.equal(r2.status,'passed',JSON.stringify({errors:r2.errors,failedChecks:r2.failedChecks}));
    console.log('PASS: rider remains visible and returns to ground after dismount.');
  }
}
