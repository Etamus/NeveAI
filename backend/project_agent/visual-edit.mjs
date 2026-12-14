import { parse } from 'parse5';

// Presentation requests do not need an invented failing click. Mixed requests
// still use behavior tests, and exceptions always take the repair route.
export function isPresentationEdit(goal) {
  const text = goal.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();
  return /\b(?:visua\w*|aparencia|estetica|estiliz\w*|layout|css|tipografia|paleta|cores|iluminacao|sombras|texturas|design|appearance|styling|styles?|typeface|typography|colou?rs?|lighting|shadows?|textures?)\b/.test(text) &&
    !/\b(?:erro\w*|bug\w*|trav\w*|falh\w*|nao funciona|nao aparece|nao consigo|tela preta|funcionalidade\w*|comportamento\w*|depois que|quando|ao clicar|apos clicar|ao apertar|ao pressionar|ao mover|ao subir|ao entrar|ao sair|not working|does not|doesn't|broken|crash\w*|behaviou?r|functional\w*|when|after clicking|on click)\b/.test(text);
}

export function presentationExcerpts(files, entry) {
  const out=[], used=new Set();
  const add=(path,line,source)=>{
    const excerpt=source.trim().slice(0,1250);
    if (excerpt && out.length<4 && !used.has(excerpt)) {
      used.add(excerpt);
      out.push({path,line,excerpt});
    }
  };
  if (typeof files[entry]==='string') {
    const nodes=[parse(files[entry],{sourceCodeLocationInfo:true})];
    while(nodes.length && out.length<3) {
      const node=nodes.pop();
      if(node.tagName==='style' && node.sourceCodeLocation?.startTag) {
        const {endLine}=node.sourceCodeLocation.startTag;
        const css=node.childNodes.map(n=>n.value??'').join('');
        const offset=css.length>1250 ? css.lastIndexOf('\n',css.length-1200)+1 : 0;
        add(entry,endLine,css);
        if(offset>0) add(entry,endLine+(css.slice(0,offset).match(/\n/g)??[]).length,css.slice(offset));
      }
      for(let i=(node.childNodes?.length??0)-1;i>=0;i--) nodes.push(node.childNodes[i]);
    }
  }
  for(const [path,source] of Object.entries(files))
    if(/\.css$/i.test(path)) add(path,1,source);
  return out;
}

export function visualChanges(before, after) {
  const previous=new Map(before?.styles ?? []);
  return (after?.styles ?? []).filter(([id,value])=>previous.has(id) && previous.get(id)!==value)
    .slice(0,12).map(([id])=>id);
}
