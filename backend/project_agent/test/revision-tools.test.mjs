import assert from 'node:assert/strict';
import test from 'node:test';
import {applyEdits, editWindows, rankedMap, rangeEdits, requestExcerpts, sourceIndex} from '../workspace.mjs';
import {validateDocument,formatOf} from '../static-check.mjs';
import {runWorkbench} from '../pi-workbench.mjs';

test('an explicitly named long function gets its return path when the excerpt budget permits',()=>{
  const source='function adjustTotalsView(){}\nfunction adjustTotals(){\n'+'  void 0;\n'.repeat(60)+'  return 10;\n}';
  const symbols=sourceIndex(source,'app.js').symbols;
  const hits=requestExcerpts(source,'Corrija a função adjustTotals',symbols);
  assert.equal(hits[0].symbol,'adjustTotals');
  assert(!editWindows(source,hits,symbols,5).includes('return 10'));
  assert(editWindows(source,hits,symbols,4096).includes('return 10'));
});

test('the map prioritizes dependencies and preserves its budget across files',()=>{
  const files={'main.js':'import {total} from "./price.js";\nfunction checkout(){return total();}',
    'price.js':'export function total(){return taxes();}\nfunction taxes(){return 1;}\nfunction unrelated(){return false;}'};
  const map=rankedMap(files,'repair checkout',p=>sourceIndex(files[p],p),800);
  assert.equal(map[0].symbol,'checkout');
  assert(map.some(n=>n.path==='price.js' && n.symbol==='total'));
  assert(map.some(n=>n.symbol==='taxes'));
  assert(!map.some(n=>n.symbol==='unrelated'));
  assert(Buffer.byteLength(JSON.stringify(map))<=800);
});

test('unique structural edits ignore layout but never guess literals, comments or duplicate matches',()=>{
  for(const path of ['a.js','a.ts','a.html']) {
    const code="const n = calculate(  2, 'x' );";
    const source=path.endsWith('html')?'<script>'+code+'</script>':code;
    const edit={old:'calculate(2,"x")',replacement:'calculate(3,"x")'};
    const revised=applyEdits({[path]:source},path,[edit]).files[path];
    assert.equal(revised,source.replace("calculate(  2, 'x' )",edit.replacement));
    assert.throws(()=>applyEdits({[path]:source.replace('2','4')},path,[edit]));
    assert.throws(()=>applyEdits({[path]:source.replace('2','/* keep */ 2')},path,[edit]));
    assert.throws(()=>applyEdits({[path]:source+'\n'+source.replace('const n','const m')},path,[edit]),/ambiguous/i);
  }
});

test('large files retain exact edits without a second full parse',()=>{
  const prefix='// header\n'.repeat(25000);
  const source=prefix+'function calculate(){return total( 2 );}';
  const files={'large.js':source};
  assert.equal(sourceIndex(source,'large.js').symbols[0].line,25001);
  assert.throws(()=>applyEdits(files,'large.js',[{old:'total(2)',replacement:'total(3)'}]),/Excerpt missing/);
  assert.equal(applyEdits(files,'large.js',[{old:'total( 2 )',replacement:'total(3)'}]).files['large.js'],
    prefix+'function calculate(){return total(3);}');
});

test('all standalone grammars parse offline without executing source',async()=>{
  for(const [ext,code] of Object.entries({
    py:'def hello():\n    raise Exception("not run")',go:'package main\nfunc main() {}\n',
    java:'class A { int n = 2; }',rs:'fn main() {}',cpp:'int main(){return 0;}',
    cs:'class A { int n = 2; }',rb:'puts "ok"',php:'<?php echo "ok";',
    sh:'echo "ok"',ps1:'Write-Output "ok"'
  })) assert.equal((await validateDocument(code,formatOf('file.'+ext))).ok,true,ext);
  await assert.rejects(validateDocument('def broken(:\n  pass','python'),/python 1:/);
});

const choice=content=>({choices:[{finish_reason:'stop',message:{content:JSON.stringify(content)}}],usage:{total_tokens:50}});
test('numbered ranges use one immutable snapshot, including duplicate lines and CRLF',()=>{
  const source='first\r\nduplicate\r\nmiddle\r\nduplicate\r\nend';
  const apply=ranges=>applyEdits({'a.html':source},'a.html',rangeEdits(source,ranges)).files['a.html'];
  assert.equal(apply([{first:2,last:3,replacement:'two\nthree'},{first:4,last:4,replacement:'four'}]),
    'first\r\ntwo\r\nthree\r\nfour\r\nend');
  for(const [first,last] of [[0,1],[1,6],[3,1],[2.1,3]]) assert.throws(()=>apply([{first,last,replacement:'x'}]));
  assert.throws(()=>apply([{first:1,last:3,replacement:'x'},{first:3,last:4,replacement:'y'}]),/overlap/i);
});

test('late functions and arrow handlers survive the bounded index of a large page',()=>{
  const source='<script>\n'+Array.from({length:550},(_,i)=>'let n'+i+'=0;').join('\n')+
    '\nfunction computeBill(){\nreturn 10;\n}\nconst onChange=()=>computeBill();\n</script>';
  const {symbols}=sourceIndex(source,'index.html');
  assert.equal(symbols.length,350);
  assert.equal(symbols.find(s=>s.name==='computeBill').endLine,554);
  assert.equal(symbols.find(s=>s.name==='onChange').line,555);
});

test('review hints distinguish missing styled elements from matched and unused IDs',async()=>{
  const source='<style>#banner,#status,#unused{color:red}</style><p id="status"></p>'+
    '<script>const byId=id=>document.getElementById(id);byId("banner");byId("status");byId("optional");</script>';
  const {findings}=await validateDocument(source,'html');
  assert.equal(findings.length,1);
  assert.equal(findings[0].kind,'unconfirmed-element');
  assert.match(findings[0].message,/#banner/);
});

test('blank numbered lines retain adjacent source exactly once without swallowing another edit',()=>{
  const source='const p=person;\r\n\r\nreturn p;';
  const apply=ranges=>applyEdits({'a.js':source},'a.js',rangeEdits(source,ranges)).files['a.js'];
  const insert={first:2,last:2,replacement:'p.walk();'};
  for(const replacement of ['p.walk();','const p=person;\np.walk();','p.walk();\nreturn p;'])
    assert.equal(apply([{...insert,replacement}]),'const p=person;\r\np.walk();\r\nreturn p;');
  const rename={first:1,last:1,replacement:'const p=actor;'};
  assert.equal(apply([rename,insert]),'const p=actor;\r\np.walk();\r\nreturn p;');
  assert.throws(()=>apply([rename,insert,{first:3,last:3,replacement:'return null;'}]));
  assert.throws(()=>apply([insert,{...insert,replacement:'p.run();'}]),/overlap/i);
});

test('numbered selections never replace unseen lines between excerpts',()=>{
  const src='a\nb\nc', listing='1|a\n3|c';
  assert.throws(()=>rangeEdits(src,[{first:1,last:3,replacement:'x'}],listing),/omitted/);
  assert.equal(rangeEdits(src,[{first:3,last:3,replacement:'x'}],listing)[0].old,'c');
});

test('a localized label on a large page resolves to the constructor and update code, not only the button',async()=>{
  const source=['<button id="recalc">Recalcular</button>','<script>',
    'function makeInvoice(){return {cost:20,tax:2};}',
    '// unrelated '+'x'.repeat(45000),
    'function total(i){return i.cost;}','function show(i){return total(i);}',
    'function reset(){return makeInvoice();}','</script>'].join('\n');
  let selected=false, reviewed=false;
  const result=await runWorkbench({filename:'index.html',mode:'edit',model:'local',contextWindow:65536,maxTokens:131072,
    source,project_context:[],instruction:'Recalcular ainda mostra o valor sem impostos, corrija.'},{
    request:async body=>{
      const prompt=body.messages.at(-1).content;
      const fields=body.response_format.json_schema.schema.properties;
      if(fields.functions){
        assert(JSON.parse(prompt).functions.includes('total'));
        selected=true;
        return choice({functions:['total','makeInvoice','notAFunction']});
      }
      assert(!prompt.includes('x'.repeat(1000)));
      assert.match(prompt,/3\|function makeInvoice/);
      if(fields.edits) {
        assert.match(prompt,/5\|function total/);
        return choice({edits:[{first:5,last:5,replacement:'function total(i){return i.cost+i.tax;}'}],checks:[]});
      }
      assert.match(JSON.parse(prompt).final_source,/return i.cost\+i.tax/);
      reviewed=true;
      return choice({valid:true,partial:false,why:'tax included'});
    }, browserCheck:async()=>({status:'passed',errors:[],failedChecks:[],screenshotHash:'preview'})
  });
  assert(result.ok,result.reason);
  assert(selected && reviewed);
  assert.equal(result.source,source.replace('return i.cost;','return i.cost+i.tax;'));
});

test('broad request sees distant code and completes an independently reviewed draft',async()=>{
  const source=['<main>Tickets</main>', '<!--'+'x'.repeat(45000)+'-->', '<footer>1</footer>'].join('\n');
  let proposals=0,reviews=0;
  const result=await runWorkbench({filename:'index.html',mode:'edit',model:'local',contextWindow:65536,maxTokens:131072,
    source,project_context:[],instruction:'Add two priority queues\nInclude a second title\nUpdate the total below'},{
    request:async body=>{
      const prompt=body.messages.at(-1).content;
      if(body.response_format.json_schema.schema.properties.edits){
        proposals++;
        assert(prompt.includes('1|<main>'));
        if(proposals===1){
          assert(prompt.includes('3|<footer>1</footer>'));
          return choice({edits:[{first:1,last:1,replacement:'<main>Urgent</main>\n<main>Normal</main>'}],checks:[]});
        }
        assert(prompt.includes('2|<main>Normal</main>'));
        assert(prompt.includes('4|<footer>1</footer>'));
        assert(prompt.includes('Missing total'));
        return choice({edits:[{first:4,last:4,replacement:'<footer>2</footer>'}],checks:[]});
      }
      reviews++;
      return choice(reviews===1?{valid:false,partial:true,why:'Missing total'}:{valid:true,partial:false,why:'Both changes'});
    },
    browserCheck:async()=>({status:'passed',screenshotHash:'tested',errors:[],failedChecks:[],interactions:[]})
  });
  assert.equal(result.ok,true,result.reason);
  assert.equal(proposals,2);
  assert.equal(reviews,2);
  assert.match(result.source,/Urgent.*Normal.*<footer>2/s);
});

test('a syntax failure is repaired inside an unpublished draft and the combined change is reviewed',async()=>{
  let attempt=0,reviewed=false;
  const source='<div>Old</div>\n<script>let total=1;</script>';
  const result=await runWorkbench({filename:'app.html',mode:'edit',model:'test',source,project_context:[],
    instruction:'Rename the title\nAdd a button\nDouble the total'},{
    request:async body=>{
      const prompt=body.messages.at(-1).content;
      if(body.response_format.json_schema.schema.properties.edits){
        if(!attempt++) return choice({edits:[{first:1,last:2,replacement:'<button>New</button>\n<script>let total=;</script>'}],checks:[]});
        assert(prompt.includes('1|<button>New</button>'));
        assert(prompt.includes('Unverified draft'));
        return choice({edits:[{first:2,last:2,replacement:'<script>let total=2;</script>'}],checks:[]});
      }
      const evidence=JSON.parse(prompt);
      assert.match(evidence.earlier_repairs[0].after,/New/);
      assert.match(evidence.edits[0].after,/total=2/);
      reviewed=true;
      return choice({valid:true,partial:false,why:'combined'});
    },
    browserCheck:async()=>({status:'passed',screenshotHash:'tested',errors:[],failedChecks:[],interactions:[]})
  });
  assert.equal(result.ok,true,result.reason);
  assert(reviewed);
  assert.equal(result.source,'<button>New</button>\n<script>let total=2;</script>');
});

test('new undefined references in unexercised handlers block approval, existing external names do not',async()=>{
  const source='<button id="buy">Buy</button>\n<script>function buy(){externalSDK.pay(1)}</script>';
  let attempts=0,reviewed=0;
  const result=await runWorkbench({filename:'app.html',mode:'edit',model:'test',source,project_context:[],
    instruction:'Update checkout\nAdd a quantity\nMultiply the price'},{
    request:async body=>{
      const prompt=body.messages.at(-1).content;
      if(body.response_format.json_schema.schema.properties.edits){
        if(!attempts++) return choice({edits:[{first:2,last:2,replacement:'<script>function buy(){externalSDK.pay(2*qty)}</script>'}],checks:[]});
        assert.match(prompt,/qty.*not defined/);
        return choice({edits:[{first:2,last:2,replacement:'<script>function buy(qty=1){externalSDK.pay(2*qty)}</script>'}],checks:[]});
      }
      reviewed++;
      return choice({valid:true,partial:false,why:'correct'});
    },
    browserCheck:async()=>({status:'passed',screenshotHash:'checked',errors:[],failedChecks:[],interactions:[]})
  });
  assert.equal(result.ok,true,result.reason);
  assert.match(result.source,/buy\(qty=1\)/);
  assert.equal(reviewed,1);
});

test('8K context, one matching symbol, eight edits and repeated input in one verified proposal',async()=>{
  const rows=Array.from({length:8},(_,i)=>'let n'+i+'=0;');
  const edits=rows.map(old=>({old,replacement:old.replace('=0','=1')}));
  const checks=Array.from({length:10},()=>({selector:'#save',action:'click'}));
  checks.push({selector:'#output',assert:'text',value:'10'});
  const result=await runWorkbench({filename:'index.html',mode:'edit',model:'local',contextWindow:8192,maxTokens:32000,
    source:'<button id="save">Save</button>\n<script>\n'+rows.join('\n')+'\n</script>',project_context:[],instruction:'Repair save\nChange the initial values\nVerify repeated input'},{
    request:async body=>{
      if(body.tools) throw Error('unexpected fallback');
      if(body.response_format.json_schema.schema.properties.edits) {
        assert(body.response_format.json_schema.schema.properties.edits.items.properties.old);
        return choice({edits,checks});
      }
      return choice({valid:true,partial:false,why:'verified'});
    },
    browserCheck:async (page,opts)=>{
      if(opts.checks.length) assert.deepEqual(opts.checks,checks);
      const failed=opts.checks.length && page.includes('=0');
      return {status:failed?'failed':'passed',screenshotHash:'capture',errors:[],
        failedChecks:failed?['#11 text #output: incorrect']:[],interactions:opts.checks.slice(0,10).map(()=> 'click')};
    }
  });
  assert.equal(result.ok,true,result.reason);
  assert.equal(result.source.match(/=1;/g).length,8);
  assert.equal(result.regression_checks[0].checks.length,11);
});
