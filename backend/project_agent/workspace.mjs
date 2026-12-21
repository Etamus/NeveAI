import { createHash } from 'node:crypto';
import { posix } from 'node:path';
import { parse as parseJS, parseExpression } from '@babel/parser';
import { parse as parseHTML } from 'parse5';
import { checkSource, exactSpan, MAX_BYTES } from './document.mjs';
import { formatOf } from './static-check.mjs';

const MAX_INLINE_PARSE_CHARS = 240_000;

export const revisionKey = files => createHash('sha256').update(JSON.stringify(Object.entries(files).sort())).digest('hex');

// Resolve all ranges against the same snapshot, then use the normal atomic
// replacement path (overlap, line endings, size limits and verification).
export function rangeEdits(source, ranges, listing) {
  const rows=source.split('\n');
  const shown=listing===undefined?null:new Set(listing.split('\n').map(row=>Number(row.split('|',1)[0])));
  return ranges.map(({first,last,replacement})=>{
    if(!Number.isSafeInteger(first) || !Number.isSafeInteger(last) ||
        first<1 || last<first || last>rows.length || typeof replacement!=='string')
      throw Error('Invalid line range. Use inclusive numbers from the current listing.');
    if(shown) for(let i=first;i<=last;i++) if(!shown.has(i))
      throw Error('Range crosses omitted lines. Split it into changes to visible lines only.');
    let old=rows.slice(first-1,last).join('\n').replace(/\r$/,'');
    if(!old.trim()) {
      // A numbered blank line is unambiguous. Anchor it to an untouched
      // adjacent line so the same exact-match and overlap guards still run.
      const available=i=>i>0 && i<=rows.length && (!shown || shown.has(i)) && rows[i-1].trim() &&
        !ranges.some(r=>r.first<=i && r.last>=i);
      const before=first-1, after=last+1;
      const prev=available(before) && rows[before-1].replace(/\r$/,'');
      const next=available(after) && rows[after-1].replace(/\r$/,'');
      const lines=replacement.split(/\r?\n/);
      if(prev && (lines[0]===prev || !next || lines.at(-1)!==next)) {
        old=rows.slice(before-1,last).join('\n').replace(/\r$/,'');
        if(lines[0]!==prev) replacement=prev+'\n'+replacement;
        first=before;
      } else if(next) {
        old=rows.slice(first-1,after).join('\n').replace(/\r$/,'');
        if(lines.at(-1)!==next) replacement+='\n'+next;
      } else throw Error('Include a nonempty source line for context.');
    }
    return {line:first,old,replacement};
  });
}

export function requestExcerpts(source, goal, symbols) {
  const words = text => (text.normalize('NFD').replace(/\p{M}/gu,'').replace(/([a-z0-9])([A-Z])/g,'$1 $2')
    .toLowerCase().match(/[a-z][a-z0-9]{2,}/g) ?? []);
  const requested = new Set(words(goal));
  const identifiers = new Set(goal.match(/[A-Za-z_$][\w$]{2,}/g) ?? []);
  if (!requested.size || !symbols.length) return [];
  const rows = source.split('\n'), names = new Map();
  const ranked = [];
  for (const { name, line, endLine } of symbols) {
    const matches = new Set(words(name + ' ' + (name.startsWith('#') ? rows[line-1] ?? '' : ''))
      .filter(word => requested.has(word)));
    const explicit = identifiers.has(name.replace(/^#/, ''));
    if (matches.size) ranked.push({ name, line, endLine,
      score: matches.size * 10 + (name.startsWith('#') ? 2 : 0) + (explicit ? 50 : 0) });
  }
  for (const hit of ranked.sort((a,b) => b.score-a.score || a.line-b.line)) {
    if (names.size >= 5) break;
    if (!names.has(hit.name)) names.set(hit.name, hit);
  }
  const used = new Set();
  return [...names.values()].flatMap(({name,line:declaration,endLine}) => {
    const exact = name.replace(/^#/, '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const word = new RegExp(`(?<![\\w$])${exact}(?![\\w$])`);
    const refs = [];
    for (let i=0; i<rows.length && refs.length<2; i++) {
      if (Math.abs(i+1-declaration)>3 && word.test(rows[i])) refs.push(i+1);
    }
    return [declaration, ...refs].flatMap(line => {
      if ([...used].some(prior => Math.abs(prior-line)<5)) return [];
      used.add(line);
      const start = Math.max(0,line-(name.startsWith('#') ? 4 : 3));
      const end = line===declaration && endLine>line ? Math.min(line+14,endLine+1) : line+3;
      return [{ symbol:name, line, excerpt:rows.slice(start,end)
        .map((row,i) => `${start+i+1}: ${row.slice(0,240)}`).join('\n').slice(0,1600) }];
    });
  }).slice(0,8);
}

// Add complete selected functions before spending space on calls or labels.
export function declarationWindow(source,symbols,names,hits,budget,tracked=[]) {
  const rows=source.split('\n'), selected=new Set();
  let remaining=budget;
  function add(start,end) {
    const candidate=[];
    let size=0;
    for(let i=Math.max(1,start);i<=Math.min(rows.length,end);i++) {
      if(selected.has(i)) continue;
      size+=Buffer.byteLength(rows[i-1])+String(i).length+2;
      if(size>remaining)return false;
      candidate.push(i);
    }
    remaining-=size;
    for(const i of candidate) selected.add(i);
    return true;
  }
  const included=[];
  const targets=tracked.filter(n=>names.includes(n));
  for(const name of new Set(names)) {
    const defs=symbols.filter(s=>s.name===name && s.endLine);
    if(defs.length!==1) continue;
    const fn=defs[0];
    if(add(fn.line,fn.endLine)) included.push(fn);
    if(targets.includes(name)) {
      const call=new RegExp('(?<![\\w$])'+name.replaceAll('$','\\$')+'\\s*\\(');
      for(let i=0;i<rows.length;i++) if(call.test(rows[i])) add(i-2,i+6);
    }
  }
  if(!included.length)return '';
  for(const h of hits) add(h.line-4,h.line+6);
  for(const fn of included) {
    add(fn.line-5,fn.line);
    // Common helpers may have hundreds of unrelated uses. Their definitions
    // suffice when the object and its actual placement sites are known.
    if(targets.length && !targets.includes(fn.name)) continue;
    for(let i=0;i<rows.length;i++) if(rows[i].includes(fn.name+'(')) add(i-3,i+5);
  }
  return [...selected].sort((a,b)=>a-b).map(i=>i+'|'+rows[i-1]).join('\n');
}

// Keep exact, unnumbered anchors. Nearby definitions and call sites often
// share an implementation pattern that is missing in a single search hit.
export function editWindows(source,hits,symbols,extraBytes=0) {
  const lines=source.split('\n'), ranges=[], spans=[];
  const functions=symbols.filter(s=>s.endLine);
  for(const {line,symbol} of hits) {
    const radius=symbol.startsWith('#')?9:6;
    spans.push({lo:line-1-radius,hi:line+radius});
    const fn=functions.find(f=>f.line===line && f.name===symbol);
    if(!fn)continue;
    // Include adjacent helpers and representative usages rather than a
    // broad slice of unrelated code between declaration and call.
    for(const other of functions.filter(f=>f===fn || Math.abs(f.endLine-line)<=3 ||
      Math.abs(f.line-fn.endLine)<=3).slice(0,3)) {
      let hi=Math.min(other.endLine,other.line+36);
      if(other===fn && hi<other.endLine && extraBytes>0) {
        const cost=Buffer.byteLength(lines.slice(hi,other.endLine).join('\n'))+1;
        if(cost<=extraBytes) { hi=other.endLine; extraBytes-=cost; }
      }
      spans.push({lo:other.line-1,hi});
      let count=0;
      for(let i=0;i<lines.length && count<4;i++) {
        if(i+1===other.line || !lines[i].includes(other.name+'('))continue;
        spans.push({lo:i-5,hi:i+5});
        count++;
      }
    }
  }
  for(const span of spans.sort((a,b)=>a.lo-b.lo)) {
    const lo=Math.max(0,span.lo), hi=Math.min(lines.length,span.hi);
    const last=ranges.at(-1);
    if(last && lo<=last.hi) last.hi=Math.max(last.hi,hi);
    else ranges.push({lo,hi});
  }
  return ranges.map(({lo,hi})=>lines.slice(lo,hi).join('\n')).join('\n\n[... omitted ...]\n\n');
}

// A missing exact anchor may be a formatting difference. Require the same
// complete syntax node (including literal values), never a fuzzy substring.
function structuralSpan(source, path, edit, trees) {
  if (source.length>MAX_INLINE_PARSE_CHARS || !/\.(?:[cm]?js|jsx|tsx?|html?)$/i.test(path) ||
      !edit.old.trim() || edit.line!==undefined && (!Number.isSafeInteger(edit.line) || edit.line<1)) return;
  const options={sourceType:'unambiguous', allowReturnOutsideFunction:true,
    plugins:[...(/\.tsx?$/i.test(path)?['typescript']:[]),...(/\.[jt]sx$/i.test(path)?['jsx']:[])]};
  const signature=node=>JSON.stringify(node,(k,v)=>['start','end','loc','extra','errors'].includes(k) ||
    (k==='comments' && !v.length)?undefined:v);
  let wanted;
  try {
    const program=parseJS(edit.old,options).program;
    if (program.body.length!==1) return;
    wanted=program.body[0];
    if (wanted.type==='ExpressionStatement' && !edit.old.trimEnd().endsWith(';')) wanted=parseExpression(edit.old,options);
    if (/Identifier|Literal/.test(wanted.type)) return;
  } catch { return; }
  if (!trees.has(path)) {
    const roots=[];
    const add=(text,offset)=>{
      try { roots.push({node:parseJS(text,options).program,offset}); } catch { /* exact only in malformed sections */ }
    };
    if (/\.html?$/i.test(path)) {
      const stack=[parseHTML(source,{sourceCodeLocationInfo:true})];
      while(stack.length) {
        const node=stack.pop(), loc=node.sourceCodeLocation;
        if (node.tagName==='script' && loc?.endTag && !node.attrs.some(a=>a.name==='src' ||
          a.name==='type' && !/^(?:module|(?:application|text)\/javascript)$/i.test(a.value)))
          add(source.slice(loc.startTag.endOffset,loc.endTag.startOffset),loc.startTag.endOffset);
        for (const child of node.childNodes??[]) stack.push(child);
      }
    } else add(source,0);
    trees.set(path,roots);
  }
  const key=signature(wanted), stack=[...trees.get(path)];
  let match;
  while(stack.length) {
    const {node,offset}=stack.pop();
    if (node.type===wanted.type && node.end-node.start<=8192 && signature(node)===key) {
      const at=offset+node.start;
      if (!edit.line || source.slice(0,at).split('\n').length===edit.line) {
        if (match) throw Error('Ambiguous structural match. Supply the starting line or more context.');
        const before=source.slice(at,offset+node.end);
        const after=source.includes('\r\n')?edit.replacement.replace(/\r?\n/g,'\r\n'):edit.replacement;
        match={at,before,after};
      }
    }
    for(const v of Object.values(node)) {
      if (Array.isArray(v)) { for(const child of v) if(child?.type) stack.push({node:child,offset}); }
      else if(v?.type) stack.push({node:v,offset});
    }
  }
  return match;
}

export function applyEdits(files, target, edits, multiFile) {
  const groups = new Map();
  const trees = new Map();
  for (const edit of edits) {
    const path = edit.path ?? target;
    if (!Object.hasOwn(files,path) || (!multiFile && path !== target) || path === 'three-r182.min.js')
      throw Error('Only existing code files in this revision are writable. Use list_files or search to find the path.');
    formatOf(path);
    let span;
    try { span=exactSpan(files[path],edit.old,edit.replacement,edit.line,{allowUnchanged:true}); }
    catch(error) {
      if (!error.message.startsWith('Excerpt missing.') || edit.old===edit.replacement) throw error;
      span=structuralSpan(files[path],path,edit,trees);
      if (!span) throw error;
    }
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
  const symbols=[], elements=[], imports=[];
  if (source.length>MAX_INLINE_PARSE_CHARS) {
    // For very large sources avoid building another full AST on the agent thread.
    let offset=0, line=1;
    for (const m of source.matchAll(/^[ \t]*(?:export\s+)?(?:async\s+)?(?:function|class|const|let|def|fn|func)\s+([\w$]+)/gm)) {
      line+=(source.slice(offset,m.index).match(/\n/g)??[]).length;
      offset=m.index;
      symbols.push({name:m[1],line});
      if (symbols.length===1000) break;
    }
    return {symbols,imports};
  }
  let lastVariable=349;
  function script(text, offset=0) {
    let ast;
    try { ast=parseJS(text,{sourceType:'unambiguous',plugins:[...(/\.tsx?$/i.test(path)?['typescript']:[]),...(/\.[jt]sx$/i.test(path)?['jsx']:[])]}).program; }
    catch { return; }
    const pending=[ast];
    while (pending.length && lastVariable>=0) {
      const node=pending.pop();
      const name=node.id?.name ?? node.key?.name;
      if (name && ['FunctionDeclaration','VariableDeclarator','ClassDeclaration','ClassMethod','TSInterfaceDeclaration',
        'TSTypeAliasDeclaration','ObjectMethod'].includes(node.type)) {
        const value=node.type==='VariableDeclarator'?node.init:node;
        const callable=['FunctionDeclaration','ArrowFunctionExpression','FunctionExpression'].includes(value?.type);
        const symbol={name,line:node.loc.start.line+offset,...(callable?{endLine:value.loc.end.line+offset}:{})};
        if(symbols.length<350) symbols.push(symbol);
        else if(callable) {
          // Late handlers must not disappear behind hundreds of local variables.
          while(lastVariable>=0 && symbols[lastVariable].endLine) lastVariable--;
          if(lastVariable>=0) symbols[lastVariable--]=symbol;
        }
      }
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
      if (attrs.id && node.sourceCodeLocation && elements.length<100)
        elements.push({name:'#'+attrs.id.slice(0,100),line:node.sourceCodeLocation.startLine});
      if (node.tagName==='script' && !attrs.src && node.sourceCodeLocation?.startTag &&
          (!attrs.type || ['module','text/javascript','application/javascript'].includes(attrs.type)))
        script(node.childNodes.map(n=>n.value??'').join(''),node.sourceCodeLocation.startTag.endLine-1);
      if (imports.length<24 && (node.tagName==='script' && attrs.src || node.tagName==='link' && attrs.href))
        imports.push((attrs.src??attrs.href).slice(0,120));
      for (const child of node.childNodes??[]) pending.push(child);
    }
  } else if (/\.[cm]?[jt]sx?$/i.test(path)) script(source);
  else {
    source.split('\n').some((row,i)=>{
      const m=/^\s*(?:(?:public|private|export|async|static|pub)\s+)*(?:def|class|fn|func|function|struct|interface)\s+([\w$]+)/.exec(row);
      if(m) symbols.push({name:m[1],line:i+1});
      return symbols.length>=500;
    });
  }
  return {symbols:[...symbols,...elements].sort((a,b)=>a.line-b.line),imports:[...new Set(imports)]};
}

// Seed symbols from the request, then propagate relevance to callers and
// dependencies. Stay within the supplied in-memory workspace and byte budget.
export function rankedMap(files, goal, index, budget) {
  const terms = new Set(goal.toLowerCase().match(/[\p{L}\d_$]{3,}/gu) ?? []);
  const nodes=[], byName=new Map(), rows=new Map();
  for (const [path,source] of Object.entries(files)) {
    if (path==='three-r182.min.js') continue;
    const lines=source.split('\n');
    rows.set(path,lines);
    for (const s of index(path).symbols) {
      const name=s.name.replace(/^#/,'');
      const parts=name.replace(/([a-z])([A-Z])/g,'$1 $2').toLowerCase().split(/[\s_-]+/);
      const hit=terms.has(name.toLowerCase()) || parts.some(p=>terms.has(p));
      const item={path,...s,base:hit?12:goal.includes(path)?3:0,edges:new Set()};
      nodes.push(item);
      if(!byName.has(name)) byName.set(name,[]);
      byName.get(name).push(item);
    }
  }
  for(const node of nodes) {
    const lines=rows.get(node.path);
    const region=lines.slice(node.line-1,Math.min(node.line+40,node.endLine??node.line+1)).join('\n').slice(0,5000);
    for(const token of new Set(region.match(/[a-zA-Z_$][\w$]*/g))) {
      const refs=byName.get(token);
      if(!refs || refs.length>4) continue;
      for(const ref of refs) if(ref!==node) {node.edges.add(ref);ref.edges.add(node);}
    }
    node.rank=node.base;
  }
  for(let round=0;round<3;round++) {
    const next=new Map(nodes.map(n=>[n,n.base]));
    for(const n of nodes) for(const ref of n.edges)
      next.set(ref,next.get(ref)+0.65*n.rank/n.edges.size);
    for(const n of nodes)n.rank=next.get(n);
  }
  const result=[];
  for(const n of nodes.sort((a,b)=>b.rank-a.rank)) {
    if(!n.rank || budget<60) break;
    const item={path:n.path,symbol:n.name,line:n.line,definition:rows.get(n.path)[n.line-1]?.trim().slice(0,180)};
    const cost=Buffer.byteLength(JSON.stringify(item))+1;
    if(cost<=budget) { result.push(item); budget-=cost; }
  }
  return result;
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
