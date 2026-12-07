const clarify=()=>Object.assign(Error('Cannot identify one bounded excerpt in the complete document for this context. Provide a unique quoted literal, identifier, or line and column.'),
  {ptMessage:'N\u00e3o foi poss\u00edvel identificar um \u00fanico trecho. Informe um texto exato entre aspas, um identificador \u00fanico ou a linha e a coluna.'});
const word=c=>c!==undefined && /[\w$]/.test(c);

export function previewDiagnostic(raw) {
  // Older worker packets wrapped the preview message in {artifact,error}.
  if (typeof raw === 'string' && raw.trimStart().startsWith('{')) {
    try {
      const obj=JSON.parse(raw);
      if (typeof obj?.artifact==='string' && typeof obj.error==='string' && Object.keys(obj).length===2)
        return obj.error;
    } catch { /* A diagnostic can itself contain braces. */ }
  }
  return raw;
}

export function undefinedName(hint) {
  return /^(?:Uncaught(?: \(in promise\))?\s+)?(?:ReferenceError:\s*)?([A-Za-z_$][\w$]*) is not defined\b/i.exec(hint.trim())?.[1];
}

export function repairAnchor(text,hint,filename) {
  // Compiler bundles and iframe stack frames use a different coordinate space.
  // Only the first error (not caller frames) identifies the failing operation.
  let first=hint.split(/\r?\n\s*(?:at\s|[\w.$]+@)/,1)[0];
  first=first.replace(/([\w.-]+\.(?:[mc]?js|jsx|css|html?|ts|tsx|json|txt)):\d+(?::\d+)?/gi,
    (s,file)=>file===filename?s:' ');
  const name=undefinedName(first);
  if (name && !coordinates(first)) {
    const hits=matches(text,name,true,0,text.length);
    if(hits.length===1) return hits[0];
  }
  const message=first.replace(/^(?:Uncaught\s+)?(?:\w*Error:\s*)?/,'').trim();
  if(message.length>=3 && message.length<=500) {
    const literal=matches(text,message,false,0,text.length);
    if(literal.length===1) return literal[0];
  }
  const call=/\b([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*) is not a function\b/.exec(first);
  if(call && !coordinates(first)) {
    const use=matches(text,call[1]+'(',false,0,text.length);
    if(use.length===1) return use[0];
  }
  return locate(text,first);
}

export function stackAnchor(text,hint,symbols,frames) {
  for(const name of symbols) {
    const frame=frames?.[name];
    if(!Array.isArray(frame)) continue;
    const [start,end]=frame.map(([line,col])=>lineRange(text,line)[0]+col-1);
    if(start<0 || start>=end || end>text.length) continue;
    const body=text.slice(start,end);
    const op=/(?:reading|setting)\s+['"]([^'"\r\n]{1,128})['"]/.exec(hint)?.[1];
    if(op) {
      const uses=matches(text,'.'+op,false,start,end);
      if(uses.length===1) return uses[0];
    }
    if(body.length<=750) return [start,end];
    try {const [a,b]=repairAnchor(body,hint,''); return [start+a,start+b];}
    catch { return [start,end]; } // Keep the known failing function, not an arbitrary caller.
  }
}

export function sourceSymbol(text,name) {
  return typeof name==='string' && /^[A-Za-z_$][\w$]{0,79}$/.test(name) && matches(text,name,true,0,text.length).length>0;
}

function matches(text,literal,words,lo,hi) {
  const hits=[];
  for (let i=lo,tries=0;hits.length<2;) {
    i=text.indexOf(literal,i);
    if (i<0 || i+literal.length>hi) break;
    if (!words || !word(text[i-1]) && !word(text[i+literal.length])) hits.push([i,i+literal.length]);
    i++;
    if (++tries>8192) throw clarify();
  }
  return hits;
}

function coordinates(hint) {
  const found=new Map();
  const patterns=[
    /\b(?:line|linha)\s*[:#]?\s*(\d{1,8})(?:(?:\s*[:,]\s*(?:(?:column|coluna|col)\s*)?|\s+(?:column|coluna|col)\s+)(\d{1,8}))?/gi,
    /\b(?:JavaScript|CSS|HTML)\s+(\d{1,8}):(\d{1,8})\b/gi,
    /[\w.-]+\.(?:[mc]?js|jsx|css|html?|ts|tsx|json|txt):(\d{1,8})(?::(\d{1,8}))?\b/gi
  ];
  for (const re of patterns) for (const m of hint.matchAll(re)) {
    const line=Number(m[1]),col=m[2]?Number(m[2]):undefined;
    if (line<1 || col===0 || found.size && !found.has(line) || found.get(line) && col && found.get(line)!==col) throw clarify();
    found.set(line,col ?? found.get(line));
  }
  return found.entries().next().value;
}
function lineRange(text,n) {
  let start=0;
  for(let i=1;i<n;i++) { const nl=text.indexOf('\n',start); if(nl<0) throw clarify(); start=nl+1; }
  let end=text.indexOf('\n',start); if(end<0) end=text.length;
  if(end>start && text[end-1]==='\r') end--;
  return [start,end];
}

// Only literal searches and trusted coordinate arithmetic. Do not translate
// document text or model-supplied strings into regexes or filesystem paths.
export function locate(text,hint) {
  const pos=coordinates(hint);
  const [lo,hi]=pos?lineRange(text,pos[0]):[0,text.length];
  if(pos?.[1]) {
    const i=lo+pos[1]-1;
    if(i>hi) throw clarify();
    return [i,Math.min(i+1,hi)];
  }
  if(pos && hi-lo<=128) return [lo,hi];
  const quoted=[...hint.matchAll(/"([^"\n]{1,256})"|'([^'\n]{1,256})'|\x60([^\x60\n]{1,256})\x60|“([^”\n]{1,256})”|‘([^’\n]{1,256})’/g)]
    .map(m=>m.slice(1).find(Boolean));
  const ids=[...hint.matchAll(/\b(?:ReferenceError\s*:\s*|(?:identifier|identificador|variable|vari[aá]vel|function|fun[cç][aã]o)\s+)([A-Za-z_$][\w$]{0,127})|([A-Za-z_$][\w$]{0,127})\s+is not defined\b/gi)]
    .map(m=>m[1] ?? m[2]);
  const tokens=hint.match(/[A-Za-z_$][\w$]{1,127}/g) ?? [];
  const codeNames=tokens.filter(s=>/[a-z][A-Z]|_|[$]|\d|^[A-Z]{3,}$/.test(s));
  for (const [list,words] of [[quoted,false],[ids,true],[codeNames,true]]) {
    const items=[...new Set(list)];
    if(items.length>24) throw clarify();
    const hits=[];
    for(const item of items) {
      const where=matches(text,item,words,lo,hi);
      if(where.length>1) throw clarify();
      if(where.length) hits.push(...where);
    }
    if(hits.length) {
      const start=Math.min(...hits.map(h=>h[0])),end=Math.max(...hits.map(h=>h[1]));
      if(end-start>192) throw clarify();
      return [start,end];
    }
  }
  throw clarify();
}

// Grow around the anchor only while the *serialized* packet fits. The model
// receives an explicitly labelled excerpt, never an unmarked file prefix.
export function fitExcerpt(text,anchor,build,fits,radius=320) {
  let lo=0,hi=radius,best;
  while(lo<=hi) {
    const n=(lo+hi)>>1;
    let start=Math.max(0,anchor[0]-n),end=Math.min(text.length,anchor[1]+n);
    if(start>0 && (/[\uDC00-\uDFFF]/.test(text[start] ?? '') || text[start]==='\n' && text[start-1]==='\r')) start--;
    if(end<text.length && (/[\uDC00-\uDFFF]/.test(text[end]) || text[end]==='\n' && text[end-1]==='\r')) end++;
    const messages=build({excerpt:text.slice(start,end),offset:start});
    if(fits(messages)) { best={messages,range:{start,end}}; lo=n+1; } else hi=n-1;
  }
  if(!best) throw Object.assign(Error('The identified excerpt and request do not fit the context/token budget. Shorten the request or increase the context.'),
    {ptMessage:'O trecho identificado e o pedido excedem o espa\u00e7o dispon\u00edvel. Encurte o pedido ou aumente a janela de contexto.'});
  return best;
}
