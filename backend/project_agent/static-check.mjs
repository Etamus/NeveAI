import { Worker, isMainThread, parentPort, workerData } from 'node:worker_threads';
import manifest from './package.json' with { type: 'json' };

// Frontend consumers can import webPartFormats from package.json without loading Node.
const formats = new Map(Object.entries(manifest.webPartFormats));
const supported = new Set(formats.values());
export function formatOf(filename) {
  // An editor hint is not authority to promote an attachment to editable source.
  const ext = /\.([a-z0-9]+)$/i.exec(filename)?.[1].toLowerCase();
  if (!formats.has(ext)) throw Error('Unsupported web part extension.');
  return formats.get(ext);
}

export async function validateDocument(source,format,signal,reference) {
  signal?.throwIfAborted();
  if (!supported.has(format)) throw Error('Unsupported web part format.');
  const worker=new Worker(new URL(import.meta.url),{workerData:{kind:'document-static-check',source,format,reference},env:{},execArgv:[],stdout:true,stderr:true,
    resourceLimits:{maxOldGenerationSizeMb:96,maxYoungGenerationSizeMb:12,stackSizeMb:3}});
  let timer,abort;
  try {
    return await new Promise((resolve,reject)=>{
      abort=()=>reject(signal.reason ?? Error('Correction cancelled.'));
      signal?.addEventListener('abort',abort,{once:true});
      timer=setTimeout(()=>reject(Error('Static check exceeded its deadline.')),4000);
      worker.once('error',()=>reject(Error('Static check could not complete.')));
      worker.once('exit',()=>reject(Error('Static check stopped unexpectedly.')));
      worker.once('message',r=>r?.ok===true ? resolve(r) : reject(Error(typeof r==='string' ? r : 'Invalid static check response.')));
    });
  } finally {
    clearTimeout(timer); signal?.removeEventListener('abort',abort); await worker.terminate();
  }
}

if (!isMainThread && parentPort && workerData?.kind==='document-static-check') {
  try {
    const {source,format,reference}=workerData;
    const missing=new Map(), findings=[], classicGlobals=Object.create(null);
    const {Linter}=await import('eslint');
    const {parse:parseCSS}=await import('css-tree');
    const linter=new Linter({configType:'eslintrc'});
    linter.defineRule('growing-loop-bound',{create(ctx){return {ForStatement(node){
      const declaration=node.init?.declarations;
      const counter=declaration?.length===1 ? declaration[0] : null;
      const test=node.test, bound=test?.right, update=node.update;
      const expr=node.body?.type==='BlockStatement' && node.body.body.length===1 ? node.body.body[0] : node.body;
      const write=expr?.type==='ExpressionStatement' ? expr.expression : null, member=write?.left, index=member?.property;
      if(counter?.id?.type!=='Identifier' || test?.type!=='BinaryExpression' || test.operator!=='<' ||
         test.left.type!=='Identifier' || test.left.name!==counter.id.name || bound?.type!=='MemberExpression' ||
         bound.computed || bound.object.type!=='Identifier' || bound.property.name!=='length' ||
         !Number.isSafeInteger(counter.init?.value) || counter.init.value<1 ||
         write?.type!=='AssignmentExpression' || write.operator!=='=' || member?.type!=='MemberExpression' ||
         !member.computed || member.object.type!=='Identifier' || member.object.name!==bound.object.name ||
         index?.type!=='BinaryExpression' || index.operator!=='*') return;
      const name=counter.id.name;
      const factor=index.left.name===name ? index.right.value : index.right.name===name ? index.left.value : undefined;
      const step=update?.type==='UpdateExpression' && update.operator==='++' && update.argument.name===name ? 1 :
        update?.type==='AssignmentExpression' && update.operator==='+=' && update.left.name===name ? update.right.value : undefined;
      if(!Number.isSafeInteger(factor) || factor<2 || !Number.isSafeInteger(step) || step<1 ||
         counter.init.value*(factor-1)+1<step) return;
      ctx.report({node:write,message:'Writing to '+bound.object.name+'[counter * '+factor+'] can expand the same array used as the loop bound and keep the loop running.'});
    }};}});
    linter.defineRule('preview-globals',{create(ctx){return {'Program:exit'(node){
      for(const v of ctx.sourceCode.getScope(node).variables)
        if(v.defs.length) classicGlobals[v.name]='readonly';
    }};}});
    function js(text,type,line=1,column=1) {
      const parserOptions={ecmaVersion:'latest',sourceType:type==='commonjs' || type==='classic'?'script':'module',
        ecmaFeatures:{jsx:type==='jsx',globalReturn:type==='commonjs'}};
      const rules={'no-dupe-args':'error','no-dupe-keys':'error','no-unreachable':'error','growing-loop-bound':'warn'};
      if(reference) {
        rules['no-undef']='error';
        if(type==='classic') rules['preview-globals']='error';
      }
      const diagnostics=linter.verify(text,{parserOptions,rules,env:{browser:true,es2022:true},
        globals:{...classicGlobals}}, {allowInlineConfig:false,filename:'document.js'});
      for(const bad of diagnostics) {
        const where='JavaScript '+(line+(bad.line||1)-1)+':'+((bad.line===1?column-1:0)+(bad.column||1))+': ';
        if(bad.ruleId==='growing-loop-bound') {
          if(findings.length<8) findings.push({kind:'growing-loop-bound',line:line+(bad.line||1)-1,message:bad.message});
          continue;
        }
        if(bad.ruleId!=='no-undef') throw Error(where+bad.message);
        const id=/^'([^']+)' is not defined/.exec(bad.message)?.[1];
        missing.set(id,(missing.get(id)??0)+1);
        if(id===reference && findings.length<16)
          findings.push({kind:'undefined-reference',line:line+(bad.line||1)-1,
            column:(bad.line===1?column-1:0)+(bad.column||1),message:bad.message,symbol:id});
      }
    }
    function css(text,line=1) {
      const options={positions:true,onParseError:e=>{throw Error('CSS '+(line+(e.line||1)-1)+':'+(e.column||1)+': '+e.message);}};
      parseCSS(text,options);
    }
    function json(text,line=1) {
      try { JSON.parse(text.replace(/^\uFEFF/,'')); }
      catch { throw Error('Invalid JSON (block starts at line '+line+').'); }
    }
    if (format==='ts' || format==='tsx') {
      const {parse}=await import('@babel/parser');
      try {
        parse(source,{sourceType:'unambiguous',plugins:format==='tsx'?['typescript','jsx']:['typescript']});
      } catch(e) {
        if (!e.loc) throw e;
        // The correction protocol recognizes JavaScript/HTML source coordinates.
        throw Error('JavaScript '+e.loc.line+':'+(e.loc.column+1)+': '+format.toUpperCase()+' '+e.reasonCode);
      }
    } else if (format==='svg') {
      const {SaxesParser}=await import('saxes');
      const parser=new SaxesParser({xmlns:true});
      const fail=reason=>{throw Error('HTML '+parser.line+':'+Math.max(1,parser.columnIndex)+': SVG '+reason);};
      parser.on('error',()=>fail('invalid XML.'));
      parser.on('doctype',()=>fail('DOCTYPE is not supported.'));
      let root=false;
      parser.on('opentag',tag=>{
        if (!root && (tag.local!=='svg' || (tag.uri && tag.uri!=='http://www.w3.org/2000/svg')))
          fail('expected an svg root.');
        root=true;
      });
      parser.write(source).close();
    } else if (format==='html') {
      const {parse}=await import('parse5');
      const tree=parse(source,{sourceCodeLocationInfo:true,onParseError:e=>{
        if (e.code!=='missing-doctype') throw Error('HTML '+e.startLine+':'+e.startCol+': '+e.code);
      }});
      const pending=[tree];
      while (pending.length) {
        const n=pending.pop();
        for (let i=(n.childNodes?.length??0)-1;i>=0;i--) pending.push(n.childNodes[i]);
        if (n.content) pending.push(n.content);
        if (!['script','style'].includes(n.tagName)) continue;
        const attr=Object.fromEntries(n.attrs.map(a=>[a.name,a.value]));
        const line=n.sourceCodeLocation?.startTag?.endLine ?? 1, type=attr.type?.trim().toLowerCase();
        if (!n.sourceCodeLocation?.endTag) throw Error('Unclosed '+n.tagName+' at line '+line+'.');
        const inline=n.childNodes.map(x=>x.value ?? '').join('');
        if (n.tagName==='style') { if (!type || type==='text/css') css(inline,line); }
        else if (!Object.hasOwn(attr,'src')) {
          if (!type || /^(?:text|application)\/(?:java|ecma)script$/.test(type)) js(inline,'classic',line,n.sourceCodeLocation.startTag.endCol);
          else if (type==='module') js(inline,'module',line,n.sourceCodeLocation.startTag.endCol);
          else if (['application/json','application/ld+json','importmap','speculationrules'].includes(type)) json(inline,line);
        }
      }
    } else if (format==='json') json(source);
    else if (format==='css') css(source);
    else js(source,format);
    parentPort.postMessage({ok:true,missing:Object.fromEntries(missing),findings});
  } catch(e) { parentPort.postMessage(String(e.message).slice(0,320)); }
}
