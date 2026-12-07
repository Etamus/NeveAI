import {parse} from 'parse5';
import {resolveBrowserVendor} from './browser-vendors.mjs';

export function browserControls(html) {
  const root=parse(html), todo=[root], result=[];
  while(todo.length && result.length<32){
    const el=todo.pop();
    for(let i=(el.childNodes?.length??0)-1;i>=0;i--)todo.push(el.childNodes[i]);
    if(!el.tagName)continue;
    const attr=Object.fromEntries(el.attrs.map(a=>[a.name,a.value]));
    if(!['button','input','select','textarea','canvas'].includes(el.tagName) &&
        attr.role!=='button' && !Object.hasOwn(attr,'onclick'))continue;
    result.push({tag:el.tagName,...(attr.id?{id:attr.id.slice(0,80)}:{}),
      label:(attr['aria-label'] || el.childNodes?.find(x=>x.nodeName==='#text')?.value || attr.value || '').trim().slice(0,64)});
  }
  return result;
}

// Translate only pinned external script src attributes in the test copy.
// Never rewrite application strings or replace a different library version.
export function offlinePreview(html, options) {
  if(!html.includes('https://'))return {html,options};
  const todo=[parse(html,{sourceCodeLocationInfo:true})], changes=[];
  const assets=[...(options.assets??[])], names=new Set(assets.map(a=>a.path)), local=new Map();
  while(todo.length){
    const el=todo.pop();
    for(const child of el.childNodes??[])todo.push(child);
    if(el.tagName!=='script')continue;
    const url=el.attrs.find(a=>a.name==='src')?.value;
    if(!url)continue;
    if(!local.has(url)){
      const vendor=resolveBrowserVendor(url);
      if(!vendor)continue;
      let path='neve-verified-vendor-'+local.size+'.js';
      while(names.has(path))path='_'+path;
      local.set(url,path);names.add(path);assets.push({path,content:vendor.body.toString('utf8')});
    }
    const loc=el.sourceCodeLocation?.attrs?.src;
    if(loc)changes.push([loc.startOffset,loc.endOffset,'src="/'+local.get(url)+'"']);
  }
  if(!changes.length)return {html,options};
  changes.sort((a,b)=>b[0]-a[0]);
  for(const [lo,hi,replacement] of changes)html=html.slice(0,lo)+replacement+html.slice(hi);
  return {html,options:{...options,assets}};
}
