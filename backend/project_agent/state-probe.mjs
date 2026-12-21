import {parse as parseHTML} from 'parse5';
import {parse as parseJS} from '@babel/parser';
import {renderedPixels} from './rendered-probe.mjs';

const pathPattern=/^[A-Za-z_$][\w$]{0,79}(?:\.(?:[A-Za-z_$][\w$]{0,79}|[0-9]{1,2})){0,6}$/;
const blocked=new Set(['__proto__','prototype','constructor']);
function pathOf(path) {
  if(typeof path!=='string' || !pathPattern.test(path)) throw Error('Invalid state probe path.');
  const parts=path.split('.');
  if(parts.some(p=>blocked.has(p))) throw Error('Invalid state probe path.');
  return parts;
}
const valueOK=v=>typeof v==='boolean' || Number.isFinite(v) && Math.abs(v)<=100000;

// Inject only in the disposable test copy; no model-authored code runs here.
export function stateProbe(html, setup, assertions) {
  if(!Array.isArray(setup) || setup.length>6 || !Array.isArray(assertions) || !assertions.length || assertions.length>6)
    throw Error('Invalid state probe count.');
  const roots=new Set();
  for(const x of setup) {
    if(!x || (x.from===undefined ? !valueOK(x.value) : x.value!==undefined)) throw Error('Invalid setup value.');
    roots.add(pathOf(x.path)[0]);
    if(x.from!==undefined) roots.add(pathOf(x.from)[0]);
    if(!x.path.includes('.')) throw Error('Setup must address an object field.');
  }
  for(const x of assertions) {
    if(!x || !['eq','neq','gte','lte','near','finite','rendered'].includes(x.op) ||
       (x.op==='near' ? !Number.isFinite(x.tolerance) || x.tolerance<0 || x.tolerance>1000 || (typeof x.other!=='string' && !valueOK(x.value))
        : x.op==='rendered' ? !x.view || x.value!==undefined || x.other!==undefined || x.tolerance!==undefined
        : x.op==='finite' ? x.value!==undefined || x.other!==undefined
        : !valueOK(x.value) || !['eq','neq'].includes(x.op) && typeof x.value!=='number')) throw Error('Invalid state assertion.');
    roots.add(pathOf(x.path)[0]);
    if(x.op==='near' && typeof x.other==='string') roots.add(pathOf(x.other)[0]);
    if (x.op==='rendered') {
      for(const kind of ['camera','scene','renderer']) roots.add(pathOf(x.view[kind])[0]);
      if(x.view.library!==undefined) roots.add(pathOf(x.view.library)[0]);
    }
  }
  const offset=scriptEnd(html,roots);
  if(offset===undefined) throw Error('State probe variables must be declared in the same inline script.');
  return insertProbe(html,offset,roots,setup,assertions);
}

function scriptEnd(html,roots,inspect) {
  const todo=[parseHTML(html,{sourceCodeLocationInfo:true})];
  let offset;
  while(todo.length && offset===undefined) {
    const node=todo.pop();
    todo.push(...(node.childNodes??[]));
    if(node.tagName!=='script' || node.attrs.some(a=>a.name==='src') || !node.sourceCodeLocation?.endTag) continue;
    const end=node.sourceCodeLocation.endTag.startOffset;
    let body;
    try { body=parseJS(html.slice(node.sourceCodeLocation.startTag.endOffset,end),{sourceType:'unambiguous'}).program.body; }
    catch { continue; }
    const declared=new Set(body.flatMap(s=>s.type==='VariableDeclaration'?s.declarations.map(d=>d.id.name):
      s.type==='ImportDeclaration'?s.specifiers.map(d=>d.local.name):[]));
    if([...roots].every(name=>declared.has(name))) {
      offset=end;
      inspect?.(body,node.sourceCodeLocation.startTag.endOffset);
    }
  }
  return offset;
}

// Capture the transform at the boundary between a factory and its caller.
// Only instrument standalone declarations in the disposable test document.
function factoryCalls(body,start) {
  const calls=[], pending=[...body];
  while(pending.length && calls.length<256) {
    const node=pending.pop();
    if(node.type==='VariableDeclaration' && node.declarations.length===1) {
      const {id,init}=node.declarations[0];
      if(id.type==='Identifier' && init?.type==='CallExpression' && init.callee.type==='Identifier' &&
          /^[\w$]{1,80}$/.test(init.callee.name) && /^[\w$]{1,80}$/.test(id.name))
        calls.push({start:start+init.start,end:start+init.end,name:init.callee.name});
    }
    for(const [key,value] of Object.entries(node)) {
      if(key==='loc') continue;
      if(Array.isArray(value)) { for(const child of value) if(child?.type) pending.push(child); }
      else if(value?.type) pending.push(value);
    }
  }
  return calls;
}

// Keep these measurements separate from the original code and from model-written tests.
export function placements(observations) {
  if(!Array.isArray(observations?.instances)) return [];
  return observations.instances.slice(0,128).filter(row=>Array.isArray(row) && row.length===13 &&
    typeof row[0]==='string' && /^[\w$]{1,80}$/.test(row[0]) && row.slice(1).every(Number.isFinite))
    .map(([factory,...v])=>({factory,initial:v.slice(0,3),placed:v.slice(3,6),world:v.slice(6,9),mesh:v.slice(9)}));
}

export function resetPlacements(observations) {
  return placements(observations).filter(p=>p.initial.some((v,i)=>v!==0 && p.placed[i]===0));
}

// Compare multiple instances, not just the first object of a given shape.
export function placementReport(before,observations,factory) {
  const original=before.filter(p=>p.factory===factory);
  const after=placements(observations).filter(p=>p.factory===factory);
  if(!original.length || after.length<original.length) return {after,passed:false};
  // A wrapper may keep its original pivot while its geometry moves. Check
  // the first mesh in world space, not the wrapper or a material change.
  const unchanged=original.some(p=>after.some(q=>p.mesh.every((v,i)=>v===q.mesh[i])));
  const stillReset=original.some(p=>after.some(q=>p.initial.some((v,i)=>v!==0 && p.placed[i]===0 &&
    q.initial[i]===v && q.placed[i]===0 && q.mesh[i]===p.mesh[i] && q.world[i]===p.world[i])));
  return {after,passed:!unchanged && !stillReset};
}

export function sceneProbe(html,scene) {
  if(!scene || !/^[A-Za-z_$][\w$]{0,79}$/.test(scene) || blocked.has(scene))return html;
  let calls=[],begin;
  const offset=scriptEnd(html,[scene],(body,start)=>{
    begin=start;
    if(!html.includes('__nevePlaced')) calls=factoryCalls(body,start);
  });
  if(offset===undefined)return html;
  const inserts=calls.flatMap(c=>[[c.start,'__nevePlaced("'+c.name+'",'],[c.end,')']]);
  let script='',last=begin;
  for(const [pos,code] of inserts.sort((a,b)=>a[0]-b[0])) {
    script+=html.slice(last,pos)+code;
    last=pos;
  }
  script+=html.slice(last,offset);
  // Hoisting preserves imports and directive prologues. Never inspect arbitrary
  // getters on unrelated values returned by helpers.
  const tracker=calls.length?`
function __nevePlaced(name,o) {
  try {
    if(o && typeof o==='object' && Object.getOwnPropertyDescriptor(o,'isObject3D')?.value===true) {
      const list=__nevePlaced.items??=new Map();
      if(!list.has(name) && list.size<64)list.set(name,[]);
      const samples=list.get(name);
      if(samples?.length<12)samples.push([name,o,o.position.toArray()]);
    }
  } catch {}
  return o;
}
`:'';
  const probe=`
;((getScene)=>requestAnimationFrame(()=>requestAnimationFrame(()=>{try{
  const root=getScene();
  if(!root?.isScene)return;
  ${tracker?`
  const instances=[];
  for(const [name,o,initial] of Array.from(__nevePlaced.items?.values()||[]).flat()) {
    let parent=o;
    for(let i=0;i<64 && parent && parent!==root;i++)parent=parent.parent;
    if(parent!==root)continue;
    const mesh=o.isMesh?o:o.getObjectByProperty('isMesh',true);
    if(!mesh)continue;
    const values=[...initial,...o.position.toArray(),...o.matrixWorld.elements.slice(12,15),...mesh.matrixWorld.elements.slice(12,15)];
    instances.push([name,...values.map(x=>Math.round(x*1000)/1000)]);
  }
  instances.sort((a,b)=>Number(b.slice(1,4).some((v,i)=>v && !b[i+4]))-Number(a.slice(1,4).some((v,i)=>v && !a[i+4])));
  instances.length=Math.min(instances.length,128);
  document.documentElement.dataset.neveInstances=JSON.stringify(instances);`:''}
  const pending=[root], groups=[];
  for(let n=0;n<3000 && pending.length && groups.length<180;n++){
    const obj=pending.pop();
    for(const child of obj.children.slice(0,500))if(child.children.length)pending.push(child);
    if(!obj.isGroup || !obj.children.length)continue;
    const shape=obj.children.slice(0,6).map(c=>String(c.geometry?.type||c.type).slice(0,32)).join(',');
    const xyz=o=>Array.from(o.matrixWorld.elements).slice(12,15).map(x=>Math.round(x*1000)/1000);
    groups.push([shape,obj.children.length,...xyz(obj),...xyz(obj.parent),obj.visible===true]);
  }
  document.documentElement.dataset.neveGroups=JSON.stringify(groups);
}catch{}})))(()=>${scene});
`;
  return html.slice(0,begin)+script+tracker+probe+html.slice(offset);
}

export function sceneChanges(original,candidate) {
  if(!Array.isArray(original) || !Array.isArray(candidate))return [];
  const valid=g=>Array.isArray(g) && g.length===9 && typeof g[0]==='string' &&
    /^[a-zA-Z0-9_,]{1,200}$/.test(g[0]) && g.slice(1,8).every(Number.isFinite) && typeof g[8]==='boolean';
  const remaining=original.slice(0,180).filter(valid);
  const changed=[];
  for(const g of candidate.slice(0,180).filter(valid)) {
    const i=remaining.findIndex(old=>old.every((v,j)=>v===g[j]));
    if(i>=0)remaining.splice(i,1);
    else changed.push(g);
  }
  const distance=({before,after})=>Math.hypot(...before.map((v,i)=>v-after[i]));
  return changed.flatMap(g=>{
    const match=remaining.filter(o=>o[0]===g[0] && o[1]===g[1]);
    if(match.length!==1 || changed.some(o=>o!==g && o[0]===g[0] && o[1]===g[1]))return [];
    return [{geometry:g[0],before:match[0].slice(2,5),after:g.slice(2,5),parent_world:g.slice(5,8),visible_flag:g[8]}];
  }).sort((a,b)=>distance(b)-distance(a)).slice(0,12);
}

function insertProbe(html,offset,roots,setup,assertions) {
  const enc=x=>JSON.stringify(x).replaceAll('<','\\u003c');
  const visual=assertions.some(a=>a.op==='rendered');
  const rootValues=[...roots].map(root=>'['+enc(root)+',()=>'+root+']');
  const probe='\n;{const roots=new Map(['+rootValues.join(',')+']);const field=p=>{const k=p.split(".");let o=roots.get(k.shift())?.();'+
    'if(!k.length)return [null,null,o];while(k.length){const n=k.shift(),d=o&&Object.getOwnPropertyDescriptor(o,n);'+
    'if(!d||!("value" in d))return [];if(!k.length)return [o,n,d.value];o=d.value;}};'+
    'const root=document.createElement("div");root.hidden=true;'+
    'if(document.body)document.body.appendChild(root);else document.addEventListener("DOMContentLoaded",()=>document.body?.appendChild(root),{once:true});'+
    'const setup='+enc(setup.map(({path,value,from})=>({path,value,from})))+';'+
    'const assignments=setup.map(a=>[a.path,a.from?field(a.from)[2]:a.value]);'+
    'let ready=true;for(const [path,value] of assignments){const [o,k,v]=field(path);'+
    'const ok=o&&typeof v===typeof value&&(typeof value==="boolean"||Number.isFinite(value)&&Math.abs(value)<=100000);'+
    'if(!ok||!Reflect.set(o,k,value)||field(path)[2]!==value)ready=false;}'+
    'const arranged=root.appendChild(document.createElement("input"));arranged.id="neve-state-setup";arranged.value=ready?"pass":"unavailable field";'+
    'const tests='+enc(assertions.map(({path,op,value,other,tolerance,view})=>({path,op,value,other,tolerance,view})))+';'+
    'const els=tests.map((_,i)=>{const e=root.appendChild(document.createElement("input"));e.id="neve-state-check-"+i;return e});'+
    (visual ? 'const renderedPixels='+renderedPixels.toString()+';'+
      'tests.forEach((a,i)=>{if(a.op!=="rendered")return;const e=els[i];e.dataset.neveRenderProbe="true";'+
      'e.addEventListener("neve-render-sample",()=>{try{const v=a.view,pixels=renderedPixels(field(a.path)[2],field(v.camera)[2],'+
      'field(v.scene)[2],field(v.renderer)[2],v.library?field(v.library)[2]:globalThis.THREE);'+
      'e.value=pixels===null?"unavailable render probe":pixels>=3?"pass":"fail (visible pixels: "+pixels+")";'+
      '}catch{e.value="unavailable render probe";}});});' : '')+
    'setInterval(()=>tests.forEach((a,i)=>{const observed=field(a.path),reference=a.other?field(a.other):null;'+
    'if(a.op==="rendered")return;'+
    'if(!observed.length||reference&&!reference.length){els[i].value="unavailable field";return;}'+
    'const v=observed[2],b=reference?reference[2]:a.value;'+
    'let finite=Number.isFinite(v);'+
    'if(v&&typeof v==="object") {const coordinates=["x","y","z","w"].map(k=>Object.getOwnPropertyDescriptor(v,k));'+
    'if(a.op!=="finite"||!coordinates[0]||!coordinates[1]||coordinates.some(d=>d&&typeof d.value!=="number"))'+
    '{els[i].value="unavailable field";return;}finite=coordinates.every(d=>!d||Number.isFinite(d.value));}'+
    'const pass=a.op==="finite"?finite:a.op==="eq"?v===b:a.op==="neq"?typeof v===typeof b&&'+
    '(typeof v!=="number"||Number.isFinite(v))&&v!==b:Number.isFinite(v)&&Number.isFinite(b)&&'+
    '(a.op==="gte"?v>=b:a.op==="lte"?v<=b:Math.abs(v-b)<=a.tolerance);'+
    'const readable=x=>typeof x==="boolean"||typeof x==="number"||x===undefined?String(x):"not primitive";'+
    'els[i].value=pass?"pass":"fail (actual: "+readable(v)+(a.other?", reference: "+readable(b):"")+")";}),80);}\n';
  return html.slice(0,offset)+probe+html.slice(offset);
}
