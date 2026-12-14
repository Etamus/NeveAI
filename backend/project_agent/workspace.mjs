import { createHash } from 'node:crypto';
import { posix } from 'node:path';
import { parse as parseJS } from '@babel/parser';
import { parse as parseHTML } from 'parse5';
import { checkSource, exactSpan, MAX_BYTES } from './document.mjs';
import { formatOf } from './static-check.mjs';

export const revisionKey = files => createHash('sha256').update(JSON.stringify(Object.entries(files).sort())).digest('hex');

export function applyEdits(files, target, edits, multiFile) {
  const groups = new Map();
  for (const edit of edits) {
    const path = edit.path ?? target;
    if (!Object.hasOwn(files,path) || (!multiFile && path !== target) || path === 'three-r182.min.js')
      throw Error('Only existing code files in this revision are writable. Use list_files or search to find the path.');
    formatOf(path);
    const span=exactSpan(files[path],edit.old,edit.replacement,edit.line,{allowUnchanged:true});
    if (span.before===span.after) continue;
    const spans = groups.get(path) ?? [];
    if (!spans.some(s=>s.at===span.at && s.before===span.before && s.after===span.after)) spans.push(span);
    groups.set(path,spans);
  }
  if (!groups.size) throw Error('All replacements are unchanged. Read the current code and submit only effective changes.');
  const next = {...files}, changes = [];
  for (const [path,spans] of groups) {
    spans.sort((a,b)=>b.at-a.at);
    let source = files[path];
    for (const [i,span] of spans.entries()) {
      const {at,before,after} = span;
      if (i && at+before.length>spans[i-1].at) throw Error('Overlapping replacements in '+path+'.');
      source=source.slice(0,at)+after+source.slice(at+before.length);
      changes.push({...(multiFile ? {path} : {}),before,after});
    }
    checkSource(source);
    next[path]=source;
  }
  if (Object.values(next).reduce((n,src)=>n+Buffer.byteLength(src),0)>MAX_BYTES) throw Error('Workspace exceeds 4 MiB.');
  return {files:next,changes};
}

export function sourceIndex(source, path) {
  const symbols=[], imports=[];
  if (source.length>240_000) return {symbols,imports};
  function script(text, offset=0) {
    let ast;
    try { ast=parseJS(text,{sourceType:'unambiguous',plugins:[...(/\.tsx?$/i.test(path)?['typescript']:[]),...(/\.[jt]sx$/i.test(path)?['jsx']:[])]}).program; }
    catch { return; }
    const pending=[ast];
    while (pending.length && symbols.length<350) {
      const node=pending.pop();
      const name=node.id?.name ?? node.key?.name;
      if (name && ['FunctionDeclaration','VariableDeclarator','ClassDeclaration','ClassMethod','TSInterfaceDeclaration',
        'TSTypeAliasDeclaration','ObjectMethod'].includes(node.type)) symbols.push({name,line:node.loc.start.line+offset});
      if (typeof node.source?.value==='string' && imports.length<24) imports.push(node.source.value.slice(0,120));
      for (const [key,value] of Object.entries(node)) {
        if (key==='loc' || key==='extra') continue;
        if (Array.isArray(value)) for (let i=value.length-1;i>=0;i--) {
          if (typeof value[i]?.type==='string') pending.push(value[i]);
        } else if (typeof value?.type==='string') pending.push(value);
      }
    }
  }
  if (/\.html?$/i.test(path)) {
    const pending=[parseHTML(source,{sourceCodeLocationInfo:true})];
    while (pending.length) {
      const node=pending.pop();
      const attrs=Object.fromEntries((node.attrs??[]).map(a=>[a.name,a.value]));
      if (attrs.id && node.sourceCodeLocation && symbols.length<350) symbols.push({name:'#'+attrs.id.slice(0,100),line:node.sourceCodeLocation.startLine});
      if (node.tagName==='script' && !attrs.src && node.sourceCodeLocation?.startTag &&
          (!attrs.type || ['module','text/javascript','application/javascript'].includes(attrs.type)))
        script(node.childNodes.map(n=>n.value??'').join(''),node.sourceCodeLocation.startTag.endLine-1);
      if (imports.length<24 && (node.tagName==='script' && attrs.src || node.tagName==='link' && attrs.href))
        imports.push((attrs.src??attrs.href).slice(0,120));
      for (const child of node.childNodes??[]) pending.push(child);
    }
  } else if (/\.[cm]?[jt]sx?$/i.test(path)) script(source);
  return {symbols:symbols.sort((a,b)=>a.line-b.line),imports:[...new Set(imports)]};
}

export function relatedSources(files, entry, query, index) {
  if(!Object.hasOwn(files,entry)) throw Error('File not available.');
  const pending=[{path:entry,via:null}], visited=new Set(), found=[];
  const resolve=(from, spec)=>{
    if(!/^[\w./-]+$/.test(spec) || spec.startsWith('//') || (!/^[./]/.test(spec) && !/\.html?$/i.test(from))) return null;
    const path=spec.startsWith('/') ? posix.normalize(spec).slice(1) : posix.join(posix.dirname(from),spec);
    return [path,...['.js','.mjs','.ts','.jsx','.tsx','/index.js','/index.ts'].map(s=>path+s)].find(p=>Object.hasOwn(files,p));
  };
  while(pending.length && visited.size<8) {
    const {path,via}=pending.shift();
    if(visited.has(path)) continue;
    visited.add(path);
    const {symbols,imports}=index(path);
    const links=[...new Set(imports.map(spec=>resolve(path,spec)).filter(Boolean))].slice(0,8);
    const hits=(query ? symbols.filter(s=>s.name===query || s.name.includes(query)) : symbols).slice(0,4);
    const rows=hits.length ? files[path].split('\n') : [];
    found.push({path,via,imports:links,symbols:hits.map(({name,line})=>({name,line,
      excerpt:rows.slice(Math.max(0,line-2),line+2).map(row=>row.slice(0,120)).join('\n')}))});
    for(const dependency of links) if(!visited.has(dependency)) pending.push({path:dependency,via:path});
  }
  return found;
}
