import {parse as parseHtml} from 'parse5';
import {parse as parseJs} from '@babel/parser';

// Test copies only. Accept a listed no-argument declaration and a real button
// ID, never a model-authored expression, command, path or event handler.
export function scenarioFunctions(html){
  const found=new Map(),todo=[parseHtml(html,{sourceCodeLocationInfo:true})];
  while(todo.length){
    const n=todo.pop();
    for(const c of n.childNodes??[])todo.push(c);
    if(n.tagName!=='script'||n.attrs.some(a=>a.name==='src')||!n.sourceCodeLocation?.endTag)continue;
    const start=n.sourceCodeLocation.startTag.endOffset;
    let tree;try{tree=parseJs(html.slice(start,n.sourceCodeLocation.endTag.startOffset),{sourceType:'unambiguous'});}catch{continue;}
    function visit(body){
      for(const stmt of body){
        const f=stmt.type==='ExportNamedDeclaration'?stmt.declaration:stmt;
        if(f?.type==='FunctionDeclaration'&&!f.generator&&f.params.length===0&&/^[a-zA-Z_$][\w$]{0,79}$/.test(f.id?.name)){
          found.set(f.id.name,found.has(f.id.name)?null:start+stmt.start);
        }
        const expr=stmt.expression;
        if(expr?.type==='CallExpression' && ['ArrowFunctionExpression','FunctionExpression'].includes(expr.callee?.type) && expr.callee.body.type==='BlockStatement')visit(expr.callee.body.body);
      }
    }
    visit(tree.program.body);
  }
  return new Map([...found].filter(([,offset])=>offset!==null));
}

export function scenarioCopy(html,{call,after}){
  const offset=scenarioFunctions(html).get(call);
  if(offset===undefined || !/^#[A-Za-z_][\w-]{0,79}$/.test(after))throw Error('Browser verification failed: scenario trigger unavailable.');
  const hook='\n{const h=e=>{if(e.isTrusted && e.target.closest?.('+JSON.stringify(after)+')){document.removeEventListener("click",h,true);requestAnimationFrame(()=>setTimeout(()=>'+call+'(),250));}};document.addEventListener("click",h,true);}\n';
  return html.slice(0,offset)+hook+html.slice(offset);
}
