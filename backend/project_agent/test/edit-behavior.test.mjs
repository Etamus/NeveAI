import test from 'node:test';
import assert from 'node:assert/strict';
import { correctDocument } from '../correct-document.mjs';

const source='<button id="up">0</button><script>up.onclick=()=>up.textContent=1</script>';
const instruction='Ao clicar no botão, mostre 3.';
const msg=obj=>({choices:[{finish_reason:'stop',message:{content:JSON.stringify(obj)}}],usage:{total_tokens:75}});
test('an explicit scope error in prose uses declaration and call evidence and replays its actual trigger',async()=>{
  for(const interaction of [false,true]){
    const opening='(function pulse(){',decl='function pulse(){',tail='display();})();',end='display();} pulse();';
    const src='<button id="start">Start</button><script>\n'+'// padding\n'.repeat(550)+
      'function display(){}\n'+opening+tail+'\n'+'// unchanged\n'.repeat(46)+
      (interaction?'document.querySelector("#start").onclick=()=>pulse();':'pulse();')+'\n</script>';
    const fixed=src.replace(opening,decl).replace(tail,end), plans=[];
    let reviews=0;
    const task={filename:'meter.html',source:src,model:'test',mode:'edit',contextWindow:8192,maxTokens:32000,
      instruction:'On this page I get ReferenceError: pulse is not defined. Please fix it.'};
    const checks=[{selector:'#start',action:'click'}];
    const r=await correctDocument(task,{request:async b=>{
      const system=b.messages[0].content,p=JSON.parse(b.messages[1].content);
      if(system.startsWith('Design')){ assert.ok(interaction);return msg({checks}); }
      if(system.startsWith('Review')){
        assert.equal(b.response_format?.type,reviews===0?'json_object':'json_schema');
        if(++reviews===1)return interaction?msg({fixed:true}):{choices:[{finish_reason:'length',message:{content:'{'}}],usage:{total_tokens:75}};
        return msg({fixed:true,before:opening,after:decl});
      }
      assert.ok(p.excerpt.includes(opening) && p.excerpt.includes('pulse();'));
      assert.ok(!p.source && p.excerpt.length<src.length/2);
      return msg({edits:[[opening,decl],[tail,end]]});
    },browserCheck:async(page,{checks})=>{
      plans.push(checks);
      return {errors:page===src && (!interaction || checks.length)?['pulse is not defined']:[],failedChecks:[]};
    }});
    assert.deepEqual(r,{ok:true,source:fixed});assert.equal(reviews,2);
    assert.deepEqual(plans,interaction?[[],checks,checks]:[[],[]]);
  }
});
test('user edits and preview diagnostics preserve a fixed browser test across retries',async()=>{
  for(const mode of ['edit','repair']){
    const plans=[], seen=[], calls=[];
    const checks=[{selector:'#up',action:'click'},{selector:'#up',assert:'text',value:'3'}];
    const task={filename:'counter.html',source,model:'fixture',...(mode==='edit'?{mode,instruction}:{diagnostic:'Wrong counter value'})};
    const r=await correctDocument(task,{request:async b=>{
      calls.push(b);
      if(calls.length===1)return msg({checks});
      if(b.messages[0].content.startsWith('Review'))return msg({fixed:true,before:'textContent=1',after:'textContent=3'});
      const p=JSON.parse(b.messages[1].content);
      assert.equal(p[mode==='edit'?'request':'error'], mode==='edit'?instruction:task.diagnostic);
      assert.equal(p.source,source);
      if(calls.length===3)assert.match(p.feedback,/Expected 3/);
      return msg({edits:[['textContent=1','textContent='+(calls.length===2?'2':'3')]]});
    },browserCheck:async (s,{checks})=>{
      plans.push(checks);seen.push(s);
      return {errors:[],failedChecks:s.includes('textContent=3')?[]:['Expected 3']};
    }});
    assert.deepEqual(r,{ok:true,source:source.replace('textContent=1','textContent=3')});
    assert.deepEqual(plans,[checks,checks,checks]);
    assert.equal(seen[0],source);
    assert.equal(calls.length,mode==='edit'?3:4);
  }
});

test('unavailable browser or runtime regression never publishes an HTML edit',async()=>{
  for(const offline of [false,true]){
    let requests=0;
    const r=await correctDocument({mode:'edit',instruction,filename:'counter.html',source,model:'fixture'},{
      request:async()=>msg(++requests===1?{checks:[]}:{edits:[['textContent=1','textContent=3']]}),
      browserCheck:async s=>{
        if(offline)throw Error('Browser verification unavailable.');
        return {errors:s===source?[]:['TypeError: no counter'],failedChecks:[]};
      }
    });
    assert.equal(r.ok,false);assert.equal(r.source,undefined);
    assert.equal(requests,offline?1:4);
  }
});

test('large code edit without a literal in the instruction selects sources before proposing edits',async()=>{
  const css='/* spacing */\n'.repeat(3600)+'\n.status { color: red; }';
  const revised=css.replace('color: red','color: green');
  const r=await correctDocument({mode:'edit',instruction:'Make the status green.',source:css,filename:'theme.css',
      contextWindow:4096,maxTokens:16384,model:'fixture'}, {request:async b=>{
    const p=JSON.parse(b.messages[1].content);
    if(p.sections)return msg({sections:[p.sections.at(-1)[0]]});
    if(p.passages)return msg({fixed:true,before:'color: red',after:'color: green'});
    assert(!p.source);assert(p.excerpts.some(x=>(x.excerpt??x.numbered).includes('.status')));
    return msg({edits:[['color: red','color: green']]});
  }});
  assert.ok(r.ok,r.reason);assert.ok(r.source===revised);
});

test('a patch to sibling JavaScript is verified inside the original page, not a synthetic blank HTML',async()=>{
  const html='<script src="main.js"></script><div id="counter">0</div>',js='const n=1;';
  const files={'app/index.html':html,'app/main.js':js,'app/theme.css':'body {color: red}'};
  const seen=[];
  const r=await correctDocument({mode:'edit',instruction:'Use 3',source:js,filename:'main.js',model:'fixture',
    preview_entry:'app/index.html',preview_target:'app/main.js',preview_files:files},{
    request:async b=>msg(b.messages[0].content.startsWith('Design')?{checks:[]}:b.messages[0].content.startsWith('Review')?
      {fixed:true,before:'n=1',after:'n=3'}:{edits:[['n=1','n=3']]}),
    browserCheck:async (page,{entryPath,assets})=>{
      assert.equal(page,html);assert.equal(entryPath,'app/index.html');assert.equal(assets.length,2);
      seen.push(assets.find(a=>a.path==='app/main.js').content);
      return {errors:[],failedChecks:[]};
    }
  });
  assert.ok(r.ok,r.reason);assert.deepEqual(seen,[js,'const n=3;']);assert.equal(files['app/main.js'],js);
});

test('a broad edit can diagnose distant causes and discard redundant pairs without discarding real changes',async()=>{
  const spacer='// surrounding unchanged code\n'.repeat(480);
  const src='const threshold=99;\n'+spacer+'const disabled=true;\n';
  const end=src.trimEnd().split('\n').length;
  let passes=0;
  const task={mode:'edit',instruction:'Make the warning visible when needed.',source:src,filename:'alarm.js',
    contextWindow:32768,maxTokens:50000,model:'fixture'};
  const r=await correctDocument(task,{request:async b=>{
    const p=JSON.parse(b.messages[1].content);
    if(b.messages[0].content.startsWith('Trace')){
      assert.ok(p.source.includes('1 const threshold=99;'));passes++;
      return msg({diagnosis:'Change both the threshold and the flag.',lines:[[1,1],[end,end]]});
    }
    if(p.passages)return msg({fixed:true,reason:'Both causes addressed.',evidence:[{id:0,effect:'The threshold now permits the warning.'},{id:1,effect:'The warning is now enabled.'}]});
    assert.equal(p.excerpts.length,2);assert.match(p.feedback,/threshold and the flag/);
    assert.match(p.excerpts[0].numbered,/1 const threshold=99/);
    return msg({edits:[['const threshold=99;','const threshold=99;'],{line:1,code:'const threshold=5;'},{line:end,through:end,code:'const disabled=false;'}]});
  }});
  assert.equal(passes,1);assert.deepEqual(r,{ok:true,source:src.replace('99','5').replace('true','false')});
});

test('an invalid smoke assertion cannot reject a change or count as a proven regression fix',async()=>{
  const open={selector:'#up',action:'click'}, impossible={selector:'#up',assert:'style',property:'width',value:'100%'};
  const runs=[];let reviewed=false;
  const result=await correctDocument({mode:'edit',instruction,filename:'counter.html',source,model:'fixture'},{
    request:async b=>{
      const system=b.messages[0].content;
      if(system.startsWith('Design'))return msg({checks:[{kind:'smoke',...open},impossible]});
      if(system.startsWith('Review')){ reviewed=true;return msg({fixed:true,before:'textContent=1',after:'textContent=3'}); }
      return msg({edits:[['textContent=1','textContent=3']]});
    },browserCheck:async (s,{checks})=>{
      runs.push(checks);
      return {screenshotHash:'captured',errors:[],failedChecks:checks.length===2?['#2 style #up: mismatch']:[]};
    }
  });
  assert.equal(result.ok,true);assert.equal(reviewed,true);assert.deepEqual(runs,[[open,impossible],[open],[open]]);
});

test('numbered replacements preserve CRLF and cannot reach uninspected lines',async()=>{
  const src='const count=1;\r\n'+'// unrelated code here\r\n'.repeat(650)+'const last=2;\r\n';
  for(const allowed of [true,false]){
    const result=await correctDocument({mode:'edit',instruction:'Increase the initial count.',filename:'values.js',source:src,
      contextWindow:32768,maxTokens:131072,model:'fixture'},{request:async b=>{
      const system=b.messages[0].content;
      if(system.startsWith('Trace'))return msg({diagnosis:'Modify the initializer.',lines:[[1,1]]});
      if(system.startsWith('Independently review'))return msg({fixed:true,reason:'Initial count raised.',evidence:[{id:0,effect:'The initializer sets three.'}]});
      return msg({edits:[{line:allowed?1:640,code:'const count=3;\n// initial value'}]});
    }});
    assert.equal(result.ok,allowed);
    if(allowed)assert.equal(result.source,src.replace('const count=1;','const count=3;\r\n// initial value'));
    else assert.equal(result.source,undefined);
  }
});

test('an unanchored runtime report without edit mode gets diagnosis, scoped changes and independent review',async()=>{
  const src='const ready=false;\n'+'// unchanged lines here\n'.repeat(620);
  const steps=[];
  const r=await correctDocument({diagnostic:'The device is still busy.',filename:'panel.js',source:src,
    contextWindow:32768,maxTokens:131072,model:'fixture'},{request:async b=>{
    const p=JSON.parse(b.messages[1].content),sys=b.messages[0].content;
    if(sys.startsWith('Trace')){steps.push('trace');return msg({diagnosis:'Device readiness flag is wrong.',lines:[[1,1]]});}
    if(sys.startsWith('Independently review')){steps.push('review');return msg({fixed:true,reason:'Corrected the readiness flag.',evidence:[{id:0,effect:'Device becomes available.'}]});}
    assert.equal(p.error,'The device is still busy.');assert.ok(!p.request && !p.source && p.excerpts[0].numbered);
    steps.push('patch');return msg({edits:[{line:1,code:'const ready=true;'}]});
  }});
  assert.deepEqual(steps,['trace','patch','review']);assert.equal(r.source,src.replace('false','true'));
});

test('compound requests cannot pass review with evidence only for the downstream effect',async()=>{
  const src='const limit=1;\nconst message="old";\n'+'// unchanged lines here\n'.repeat(620);
  const r=await correctDocument({mode:'edit',instruction:'Fix premature warnings and the warning text.',filename:'warnings.js',source:src,
    contextWindow:32768,maxTokens:131072,model:'fixture'},{request:async b=>{
    const sys=b.messages[0].content;
    if(sys.startsWith('Trace'))return msg({diagnosis:'Two outcomes.',lines:[[1,2]],obligations:[
      {outcome:'No early warning.',first:1,last:1},{outcome:'Correct wording.',first:2,last:2}]});
    if(sys.startsWith('Independently review'))return msg({fixed:true,reason:'Changed wording.',evidence:[{id:0,effect:'Shows the new text.'}],
      coverage:[{outcome:1,changes:[0]}]});
    return msg({edits:[{line:2,code:'const message="new";'}]});
  }});
  assert.equal(r.ok,false);assert.equal(r.source,undefined);
});

test('retry can keep a validated source hunk by ID and add a distant missing fix',async()=>{
  const src='const limit=1;\n'+'// unchanged lines here\n'.repeat(620)+'const message="old";';
  let attempt=0;
  const r=await correctDocument({mode:'edit',instruction:'Fix premature warnings and their wording.',filename:'warnings.js',source:src,
    contextWindow:32768,maxTokens:131072,model:'fixture'},{request:async b=>{
    const sys=b.messages[0].content,p=JSON.parse(b.messages[1].content);
    if(sys.startsWith('Trace'))return msg({diagnosis:'Change both conditions.',lines:[[1,1],[622,622]]});
    if(sys.startsWith('Independently review'))return msg({fixed:attempt===2,reason:'Check the warning limit too.',evidence:[{id:0,effect:'Threshold corrected.'}]});
    if(++attempt===1)return msg({edits:[{line:622,code:'const message="new";'}]});
    assert.equal(p.previous_changes[0].line,622);
    return msg({keep:[0],edits:[{line:1,code:'const limit=9;'}]});
  }});
  assert.equal(r.source,src.replace('=1','=9').replace('old','new'));assert.equal(attempt,2);
});

test('multi-location review must ground its verdict in changes actually staged',async()=>{
  const src='const enabled=false;\n'+'// unchanged lines here\n'.repeat(620);
  const r=await correctDocument({mode:'edit',instruction:'Enable this control.',filename:'control.js',source:src,
    contextWindow:32768,maxTokens:131072,model:'fixture'},{request:async b=>{
    const sys=b.messages[0].content;
    if(sys.startsWith('Trace'))return msg({diagnosis:'Change the flag.',lines:[[1,1]]});
    if(sys.startsWith('Independently review'))return msg({fixed:true,reason:'Looks fine.',evidence:[{id:19,effect:'The guard is now enabled.'}]});
    return msg({edits:[{line:1,code:'const enabled=true;'}]});
  }});
  assert.equal(r.ok,false);assert.equal(r.source,undefined);
});

test('a declared scenario triggers a genuine click even when the planner omits that setup step',async()=>{
  const src='<button id="start">Start</button><output></output>\n'+
    '<script>function notice(){document.querySelector("output").textContent="old";}</script>\n'+
    '<!-- filler -->\n'.repeat(830);
  const runs=[];
  const r=await correctDocument({mode:'edit',instruction:'Correct the notice.',filename:'notice.html',source:src,model:'fixture',
    contextWindow:32768,maxTokens:131072},{request:async b=>{
      const sys=b.messages[0].content;
      if(sys.startsWith('Trace'))return msg({diagnosis:'Fix the notice.',lines:[[2,2]]});
      if(sys.startsWith('Design'))return msg({kind:'regression',trigger:{call:'notice',after:'#start'},
        checks:[{selector:'output',assert:'text',value:'new'}]});
      if(sys.startsWith('Independently review'))return msg({fixed:true,reason:'Text corrected.',evidence:[{id:0,effect:'Updates the notice message.'}]});
      return msg({edits:[['textContent="old"','textContent="new"']]});
    },browserCheck:async(page,{checks})=>{
      const instrumented=page.includes('e.isTrusted');runs.push(instrumented);
      if(instrumented)assert.deepEqual(checks[0],{selector:'#start',action:'click'});
      return {errors:[],failedChecks:instrumented && page.includes('textContent="old"')?['#2 text output: mismatch']:[]};
    }});
  assert.equal(r.source,src.replace('textContent="old"','textContent="new"'));assert.deepEqual(runs,[true,true,false]);
});
