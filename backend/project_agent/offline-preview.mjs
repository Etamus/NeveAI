import {parse} from 'parse5';
import {parse as parseJavaScript} from '@babel/parser';
import {posix} from 'node:path';
import {localBrowserModuleUrl,resolveBrowserVendor} from './browser-vendors.mjs';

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

function inspectInputs(html, assets) {
  const nodes=[parse(html)], scripts=[], controls=new Set(), renderers=[];
  let hasCanvas=false, bytes=0, key, launchKey, listensForKeys=false;
  while(nodes.length) {
    const node=nodes.pop();
    nodes.push(...(node.childNodes??[]));
    if(node.tagName==='canvas') hasCanvas=true;
    if(node.tagName==='script' && !node.attrs.some(a=>a.name==='src'))
      scripts.push(node.childNodes.map(n=>n.value??'').join(''));
  }
  for(const a of assets??[]) if(/\.m?js$/i.test(a.path)) scripts.push(a.content);
  const selectorOf=node=>{
    if(node?.type!=='CallExpression' || node.callee.type!=='MemberExpression' ||
      node.callee.object.name!=='document' || node.callee.computed || node.arguments.length!==1) return null;
    const value=node.arguments[0].value;
    if(typeof value!=='string') return null;
    if(node.callee.property.name==='getElementById') return '#'+value;
    return node.callee.property.name==='querySelector' ? value : null;
  };
  const keys={'KeyW':'w','KeyA':'a','KeyS':'s','KeyD':'d',ArrowUp:'ArrowUp',ArrowDown:'ArrowDown',ArrowLeft:'ArrowLeft',ArrowRight:'ArrowRight'};
  for(const script of scripts) {
    bytes+=script.length;
    if(bytes>300_000) break;
    let ast;
    try { ast=parseJavaScript(script,{sourceType:'unambiguous'}).program; } catch { continue; }
    const pending=[ast];
    while(pending.length) {
      const n=pending.pop();
      let selector;
      if(n.type==='CallExpression' && n.callee.type==='MemberExpression' && !n.callee.computed &&
        n.callee.property.name==='addEventListener' && n.arguments[0]?.value==='click') selector=selectorOf(n.callee.object);
      if(n.type==='CallExpression' && (n.callee.name==='addEventListener' || n.callee.property?.name==='addEventListener') &&
        n.arguments[0]?.value==='keydown') listensForKeys=true;
      if(hasCanvas) {
        const keys=n.type==='BinaryExpression' && ['===','=='].includes(n.operator)
          ? [n.left.value,n.right.value] : n.type==='SwitchCase' ? [n.test?.value] : [];
        if(keys.includes('Enter')) launchKey='Enter';
        else if(!launchKey && keys.includes('Space')) launchKey='Space';
      }
      if(renderers.length<4 && n.type==='CallExpression' && n.callee.type==='MemberExpression' && !n.callee.computed &&
        n.callee.property.name==='render' && n.callee.object.type==='Identifier' &&
        n.arguments[0]?.type==='Identifier' && n.arguments[1]?.type==='Identifier') {
        const view={renderer:n.callee.object.name,scene:n.arguments[0].name,camera:n.arguments[1].name};
        if(!renderers.some(r=>r.renderer===view.renderer && r.scene===view.scene && r.camera===view.camera)) renderers.push(view);
      }
      if(n.type==='AssignmentExpression' && n.left.type==='MemberExpression' && !n.left.computed && n.left.property.name==='onclick')
        selector=selectorOf(n.left.object);
      if(selector && /^#[A-Za-z_][\w-]{0,79}$/.test(selector) && controls.size<24) controls.add(selector);
      if(hasCanvas && n.type==='MemberExpression') {
        const v=n.computed?n.property.value:n.property.name;
        if(Object.hasOwn(keys,v) && (!key || keys[v]==='w')) key=keys[v];
      }
      for(const [field,value] of Object.entries(n)) {
        if(field==='loc') continue;
        if(Array.isArray(value)) for(const child of value) { if(child?.type) pending.push(child); }
        else if(value?.type) pending.push(value);
      }
    }
  }
  return {controls:[...controls],key,renderers,launchKey:listensForKeys?launchKey:undefined};
}

export const browserRenderers=html=>html.includes('.render(') ? inspectInputs(html).renderers : [];

const strictDirective = '"use strict";';
const classicType = value => !value || /^(?:text|application)\/(?:java|ecma)script$/.test(value);
const strictAsset = source => {
  const header = /^\uFEFF?#![^\r\n]*(?:\r?\n|$)/.exec(source)?.[0];
  return header ? header + (header.endsWith('\n') ? '' : '\n') + strictDirective + source.slice(header.length)
    : strictDirective + source;
};

// The sidebar bundles inline and local classic JavaScript into an ES module.
// Reproduce its strict binding rules in the test copy, not in the saved artifact.
export function offlinePreview(html, options) {
  if(options.smokeStart) {
    const {controls,key,launchKey}=inspectInputs(html,options.assets);
    options={...options,smokeCandidates:controls,smokeKey:key,smokeLaunchKey:launchKey};
  }
  if(!options.strictPreviewScripts && !html.includes('https://'))return {html,options};
  const todo=[parse(html,{sourceCodeLocationInfo:true})], changes=[];
  const assets=[...(options.assets??[])], names=new Set(assets.map(a=>a.path)), local=new Map();
  const strictAssets=new Set();
  const linePadding=(lo,hi)=>'\n'.repeat((html.slice(lo,hi).match(/\n/g)??[]).length);
  while(todo.length){
    const el=todo.pop();
    for(const child of el.childNodes??[])todo.push(child);
    if(el.tagName==='link' && options.optionalOfflineFonts){
      const props=Object.fromEntries(el.attrs.map(a=>[a.name,a.value]));
      if(props.rel?.toLowerCase()==='stylesheet' && /^https:\/\/fonts\.googleapis\.com\/css2?\?family=/i.test(props.href??'') && el.sourceCodeLocation)
        changes.push([el.sourceCodeLocation.startOffset,el.sourceCodeLocation.endOffset,linePadding(el.sourceCodeLocation.startOffset,el.sourceCodeLocation.endOffset)]);
    }
    if(el.tagName!=='script')continue;
    const props=Object.fromEntries(el.attrs.map(a=>[a.name,a.value]));
    const url=props.src;
    const type=props.type?.split(';')[0].trim().toLowerCase();
    const location=el.sourceCodeLocation;
    if(type==='importmap' && !url && location?.endTag) {
      // Rewrite only pinned local dependencies in the test copy. The artifact
      // itself and the browser's network policy remain unchanged.
      const start=location.startTag.endOffset, end=location.endTag.startOffset;
      let map;
      try { map=JSON.parse(html.slice(start,end)); } catch { /* Report native import-map errors. */ }
      let changed=false;
      for(const entries of [map?.imports,...Object.values(map?.scopes??{})]) {
        if(!entries || typeof entries!=='object' || Array.isArray(entries)) continue;
        for(const [key,value] of Object.entries(entries)) {
          const local=localBrowserModuleUrl(value);
          if(local) { entries[key]=local;changed=true; }
        }
      }
      if(changed) {
        // Keep script line numbers intact for diagnostics.
        changes.push([start,end,JSON.stringify(map).replace(/</g,'\\u003c')+linePadding(start,end)]);
      }
    }
    if(options.strictPreviewScripts && classicType(type) && el.sourceCodeLocation?.endTag) {
      if(url===undefined) {
        const offset=el.sourceCodeLocation.startTag.endOffset;
        changes.push([offset,offset,strictDirective]);
      } else if(!/^(?:[a-z][a-z\d+.-]*:|\/\/)/i.test(url) && /\.js(?:[?#]|$)/i.test(url)) {
        const sourcePath=url.split(/[?#]/,1)[0];
        const path=sourcePath.startsWith('/') ? posix.normalize(sourcePath).slice(1)
          : posix.join(posix.dirname(options.entryPath??'index.html'),sourcePath);
        if(names.has(path)) strictAssets.add(path);
      }
    }
    if(!url)continue;
    if(type==='module' && location?.attrs?.src) {
      const local=localBrowserModuleUrl(url);
      if(local && !local.endsWith('/')) {
        const loc=location.attrs.src;
        changes.push([loc.startOffset,loc.endOffset,'src="'+local+'"'+linePadding(loc.startOffset,loc.endOffset)]);
        continue;
      }
    }
    if(!local.has(url)){
      const vendor=resolveBrowserVendor(url);
      if(!vendor)continue;
      let path='neve-verified-vendor-'+local.size+'.js';
      while(names.has(path))path='_'+path;
      local.set(url,path);names.add(path);assets.push({path,content:vendor.body.toString('utf8')});
    }
    const loc=el.sourceCodeLocation?.attrs?.src;
    if(loc)changes.push([loc.startOffset,loc.endOffset,'src="/'+local.get(url)+'"'+linePadding(loc.startOffset,loc.endOffset)]);
  }
  if(!changes.length && !strictAssets.size)return {html,options};
  changes.sort((a,b)=>b[0]-a[0]);
  for(const [lo,hi,replacement] of changes)html=html.slice(0,lo)+replacement+html.slice(hi);
  return {html,options:{...options,assets:assets.map(asset=>strictAssets.has(asset.path)
    ? {...asset,content:strictAsset(asset.content)} : asset)}};
}
