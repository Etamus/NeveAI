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
    if([...roots].every(name=>declared.has(name))) offset=end;
  }
  if(offset===undefined) throw Error('State probe variables must be declared in the same inline script.');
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
