import test from 'node:test';
import assert from 'node:assert/strict';
import { runWorkbench } from '../pi-workbench.mjs';
import { offlinePreview } from '../offline-preview.mjs';
import { stateProbe } from '../state-probe.mjs';
import { runBrowserCheck } from '../browser-check.mjs';
import { exactSpan } from '../document.mjs';
import { validateDocument } from '../static-check.mjs';
import { applyEdits, relatedSources, sourceIndex } from '../workspace.mjs';
import { Inference } from '../inference.mjs';
import { isPresentationEdit, visualChanges } from '../visual-edit.mjs';

const init = {model:'local/test',filename:'index.html',lang:'pt-BR',contextWindow:8192,maxTokens:16384};
const usage={prompt_tokens:100,completion_tokens:80,total_tokens:180};
const choice=(message,finish_reason='stop')=>({choices:[{message,finish_reason}],usage});
const tool=(name,args,i)=>choice({tool_calls:[{id:'call_'+i,type:'function',function:{
  name,arguments:typeof args==='string'?args:JSON.stringify(args)
}}]},'tool_calls');
const html = js => '<!doctype html><html><body><button id="go">Go</button><script>'+js+'</script></body></html>';
const report=(errors=[],failedChecks=[])=>({status:errors.length || failedChecks.length?'failed':'passed',errors,failedChecks,screenshotHash:'capture'});
const reviewsPatch=body=>body.response_format?.json_schema?.name==='edit_verdict' &&
  Array.isArray(JSON.parse(body.messages[1].content).edits);

test('presentation edits do not replace behavior or exception checks',()=>{
  for (const goal of ['Melhore o visual', 'Polir a tipografia e a iluminação', 'Improve the layout and colors'])
    assert(isPresentationEdit(goal),goal);
  for (const goal of ['Melhore o visual e corrija o erro de inicialização', 'O visual trava ao clicar', 'My layout goes black when I start'])
    assert(!isPresentationEdit(goal),goal);
  assert.deepEqual(visualChanges({styles:[['#go','gray'],['body:0','black']]},
    {styles:[['#go','blue'],['body:0','black'],['#new','red']]}),['#go']);
});

test('presentation edit can patch directly, compare rendered styles and preserve saved interactions',async()=>{
  const source=html('document.querySelector("#go").onclick=e=>e.target.textContent="Started";')
    .replace('<html>','<html><head><style>button{color:red}</style></head>');
  const checks=[{selector:'#go',action:'click'},{selector:'#go',assert:'text',value:'Started'}];
  const visited=[];
  let calls=0;
  const result=await runWorkbench({...init,source,mode:'edit',instruction:'Melhore a paleta e o visual do botão',
    project_context:[{role:'user',text:'Create a working start button.'}],regression_checks:[{checks}]},{
    request:async body=>{
      calls++;
      if (reviewsPatch(body)) {
        const evidence=JSON.parse(body.messages[1].content);
        assert.equal(evidence.verification,'presentation');
        assert.deepEqual(evidence.appearance.startup.rendered_styles_changed,['#go']);
        assert.deepEqual(evidence.appearance.after_saved_interactions[0].rendered_styles_changed,['#go']);
        return choice({content:'{"valid":true,"why":"The visible button color changed without removing its action."}'});
      }
      assert(body.messages.some(m=>m.content?.includes?.('style_excerpts')));
      return tool('patch',{edits:[{old:'color:red',replacement:'color:#034b8e'}]},calls);
    },
    browserCheck:async (page,{checks,visual})=>{
      assert.equal(visual,true);
      const changed=page.includes('#034b8e');
      visited.push([changed,checks.length]);
      return {...report(),screenshotHash:changed?'updated':'original',observations:{styles:[['#go',changed?'blue':'red']]}};
    }
  });
  assert.equal(result.ok,true,result.reason);
  assert.equal(calls,2);
  assert.deepEqual(visited,[[false,0],[false,2],[true,0],[true,2]]);
  assert.deepEqual(result.regression_checks,[{checks}]);
});

test('workspace edits are atomic, restricted to existing code, and resolve all anchors on the same revision',()=>{
  const files={'index.html':'<p id="summary">Old</p>','src/cost.js':'export const rate=3;','data.txt':'private'};
  const first={path:'src/cost.js',old:'rate=3',replacement:'rate=4'};
  for(const path of ['../other.js','constructor','data.txt','new.js'])
    assert.throws(()=>applyEdits(files,'index.html',[first,{path,old:'private',replacement:'changed'}],true));
  assert.throws(()=>applyEdits(files,'index.html',[first],false));
  assert.throws(()=>applyEdits(files,'index.html',[first,{...first,old:'const rate=3'}],true),/Overlapping/);
  assert.equal(files['src/cost.js'],'export const rate=3;');
  assert.throws(()=>applyEdits(files,'index.html',[{old:'Old',replacement:'Old'}],true),/unchanged/);
  const edited=applyEdits(files,'index.html',[first,first,{old:'Old',replacement:'Old'},{old:'Old',replacement:'New'}],true);
  assert.equal(edited.changes.length,2);
  assert.equal(edited.files['src/cost.js'],'export const rate=4;');
  assert.equal(edited.files['index.html'],'<p id="summary">New</p>');
});

test('indexed imports and declarations use real source lines instead of matching comments',()=>{
  const text='<script type="module">\n// function unrelated(){}\nimport {fee} from "./money.js";\nfunction price(){return fee;}\n</script>\n<p id="price">0</p>';
  assert.deepEqual(sourceIndex(text,'index.html'),{imports:['./money.js'],symbols:[{name:'price',line:4},{name:'#price',line:6}]});
  assert.deepEqual(sourceIndex('export interface Entry { id: number }','catalog.ts').symbols,[{name:'Entry',line:1}]);
});

test('dependency navigation follows only project imports and selects the requested declaration',()=>{
  const files={'views/index.html':'<script src="../src/ui.js"></script>',
    'src/ui.js':'import {quote} from "./billing"; import "unrelated.js";',
    'src/billing.ts':'import "./ui.js"; export function quote(){return 10;} export const state=0;',
    'unrelated.js':'export function quote(){throw Error("not a dependency");}'};
  const hit=relatedSources(files,'views/index.html','quote',path=>sourceIndex(files[path],path));
  assert.deepEqual(hit.map(entry=>entry.path),['views/index.html','src/ui.js','src/billing.ts']);
  assert.match(hit[2].symbols[0].excerpt,/function quote/);
  assert.deepEqual(hit[2].symbols.map(item=>item.name),['quote']);
});

test('a saved passing replay rejects later regressions without asking the model to rewrite the test',async()=>{
  const source=html('const earlier="keep";const current="old";');
  const checks=[{selector:'#go',action:'click'},{selector:'#go',assert:'text',value:'keep'}];
  const tests=[{checks}];
  let turns=0, replays=0;
  const result=await runWorkbench({...init,source,mode:'edit',instruction:'Change current only.',regression_checks:tests},{
    request:async body=>{
      if(body.response_format) return choice({content:'{"checks":[]}'});
      if(++turns===1) return tool('patch',{edits:[{old:'const earlier="keep";const current="old";',replacement:'const earlier="broken";const current="new";'}]},1);
      assert.match(body.messages.at(-1).content,/previously passing saved test/);
      return tool('patch',{edits:[{old:'current="old"',replacement:'current="new"'}]},2);
    },
    browserCheck:async(page,{checks:plan})=>{
      if(plan.length) {
        replays++;
        assert.deepEqual(plan,checks);
        if(page.includes('"broken"')) return report([],['#2 text #go: expected keep']);
      }
      return report();
    }
  });
  assert.ok(result.ok,result.reason);
  assert.equal(result.source,source.replace('current="old"','current="new"'));
  assert.deepEqual(result.regression_checks,tests);
  assert.equal(replays,3);
});

test('budget receipts discount only parent-accounted tokens; a preflight refusal is free',async()=>{
  const deliver=new Inference(init,async()=>({...choice({content:'ok'}),neve_budget_charge:90}));
  await deliver.dispatch({},512,()=>512);
  assert.equal(deliver.remaining,init.maxTokens-90);
  const refuse=new Inference(init,async()=>{throw Error('Coding prompt exceeds the context window.');});
  await assert.rejects(refuse.dispatch({},512,()=>512),/context window/);
  assert.equal(refuse.remaining,init.maxTokens);
  assert.equal(refuse.limit,'context');
});

test('prompt recovery keeps the original request and recent evidence after trimming old tool pairs',async()=>{
  let attempts=0;
  const instruction='Replace only the name of the first exported constant.';
  const source='export const originalName = 1;';
  const revised=await runWorkbench({...init,filename:'lib.mjs',source,mode:'edit',instruction}, {
    request:async body=>{
      attempts++;
      if(attempts===1) return tool('read_lines',{start:1,lines:1},1);
      if(attempts===2) throw Error('Coding prompt exceeds the context window.');
      assert.match(body.messages[1].content,/first exported constant/);
      const {workbench_checkpoint:checkpoint}=JSON.parse(body.messages[2].content);
      assert.deepEqual(checkpoint.recent_excerpts,['1: '+source]);
      assert.equal(body.messages.some(m=>m.role==='tool'),false);
      return tool('patch',{edits:[{old:'originalName',replacement:'revisedName'}]},2);
    }
  });
  assert.deepEqual(revised,{ok:true,source:'export const revisedName = 1;'});
});

test('real Chromium witnesses a form regression and keeps both sibling edits without rewriting the entry',
  {skip:process.platform!=='win32'||process.arch!=='x64'},async()=>{
    const source='<input id="quantity"><select id="type"><option value="basic">Basic</option><option value="plus">Plus</option></select>'+
      '<button id="calc">Calculate</button><output id="total">Idle</output><script type="module" src="./ui.js"></script>';
    const ui='import {price} from "./price.js"; document.querySelector("#calc").onclick=()=>{'+
      'const quantity=document.querySelector("#quantity").value; const type=document.querySelector("#type").value;'+
      'document.querySelector("#total").textContent=String(price(quantity,type));};';
    const price='export function price(quantity,type){ return quantity + (type === "plus" ? 10 : 5); }';
    const checks=[{selector:'#quantity',action:'fill',value:'2'},{selector:'#type',action:'select',value:'plus'},
      {selector:'#calc',action:'click'},{selector:'#total',assert:'text',value:'12 credits'}];
    const recording=[],steps=[];
    let turns=0;
    const result=await runWorkbench({...init,mode:'edit',preview_entry:'index.html',source,
      preview_files:{'index.html':source,'ui.js':ui,'price.js':price},project_context:[],
      instruction:'The total on Calculate should add the numeric quantity and the plan cost, and show credits.'},{
      step:message=>steps.push(message), browserCheck:async (page,options)=>{
        assert.equal(page,source);
        const result=await runBrowserCheck(page,options);
        recording.push({checks:options.checks,result});
        return result;
      }, request:async body=>{
        if(body.response_format) return choice({content:'{"valid":true,"why":"Checks the selected plan and displayed total."}'});
        if(++turns===1) return tool('inspect_browser',{checks:checks.slice(0,2)},1);
        if(turns===2) {
          const controls=JSON.parse(body.messages.at(-1).content).visible_controls;
          assert.ok(controls.some(c=>c.selector==='#calc' && c.label==='Calculate'));
          return tool('set_test',{checks},2);
        }
        return tool('patch',{edits:[{path:'ui.js',old:'String(price(quantity,type))',replacement:'price(quantity,type) + " credits"'},
          {path:'price.js',old:'return quantity +',replacement:'return Number(quantity) +'}]},3);
      }
    });
    assert.ok(result.ok,result.reason);
    assert.equal(result.source,source);
    assert.deepEqual(result.regression_checks,[{checks}]);
    assert.deepEqual(Object.keys(result.files),['ui.js','price.js']);
    const replay=recording.filter(r=>r.checks.length===4);
    assert.deepEqual(replay.map(({result})=>result.status),['failed','passed']);
    assert.deepEqual(replay.map(r=>r.checks),[checks,checks]);
    assert.ok(steps.some(s=>s.includes('Falha reproduzida')));
    // Independent test: the other plan and more than one interaction still work.
    const regression=await runBrowserCheck(source,{assets:Object.entries(result.files).map(([path,content])=>({path,content})),
      checks:[...checks.slice(0,3),checks[3],{selector:'#type',action:'select',value:'basic'},checks[2],{...checks[3],value:'7 credits'}]});
    assert.equal(regression.status,'passed',JSON.stringify(regression.failedChecks));
  });

test('an exact start line disambiguates repeated snippets without guessing',()=>{
  const source='if (right) {\r\n  pos -= 3;\r\n}\r\nif (left) {\r\n  pos -= 3;\r\n}\r\n';
  assert.throws(()=>exactSpan(source,'pos -= 3;','pos += 3;'),/Matching lines: 2, 5/);
  assert.equal(exactSpan(source,'pos -= 3;','pos += 3;',2).at,source.indexOf('pos -= 3;'));
  assert.equal(exactSpan(source,'pos -= 3;','pos += 3;',5).at,source.lastIndexOf('pos -= 3;'));
  assert.throws(()=>exactSpan(source,'pos -= 3;','pos += 3;',4),/ambiguous/);
  assert.throws(()=>exactSpan('x(); x();','x();','y();',1),/ambiguous/);
  assert.throws(()=>exactSpan(source,'pos -= 3;','pos -= 3;',2),/unchanged/);
});

test('the growing-bound diagnostic locates array writes without flagging finite copy loops',async()=>{
  const source='const input=[1,2,3,4,5]; const a=input.slice();\nfor(let i=1;i<a.length;i+=3){a[i*3]=input[i];}\n'+
    'const b=[]; for(let i=0;i<input.length;i++){b[i*3]=input[i];}\nfor(let i=0;i<a.length;i++){a[i]=0;}';
  const {findings}=await validateDocument(source,'js');
  assert.deepEqual(findings.map(({kind,line})=>[kind,line]),[['growing-loop-bound',2]]);
});

test('a reported browser exception cannot be fixed by a patch that never ran there',async()=>{
  const source=html('const a=new Array(-1);');
  const result=await runWorkbench({...init,source,mode:'edit',project_context:[],instruction:'Esta dando Invalid array length'}, {
    request:async()=>choice({content:'Unable to run the browser.'}),
    browserCheck:async()=>({status:'unavailable',reason:'Chromium did not start.',errors:[],failedChecks:[]})
  });
  assert.equal(result.ok,false);
  assert.match(result.reason,/confirmar a correção do erro no navegador/);
  assert.equal(result.source,undefined);
});

test('a matching static warning is not a reproduced browser exception',async()=>{
  const source=html('function neverCalled(){ return missingThing(); }');
  let calls=0;
  const result=await runWorkbench({...init,source,mode:'edit',instruction:'ReferenceError: missingThing is not defined',project_context:[]},{
    request:async()=>++calls===1 ? tool('patch',{edits:[{old:'return missingThing();',replacement:'return false;'}]},1)
      : choice({content:'The exception could not be reproduced.'}),
    browserCheck:async()=>report()
  });
  assert.equal(result.ok,false);
  assert.equal(result.source,undefined);
});

test('a candidate that makes a previously reachable browser unavailable is not published',async()=>{
  const source=html('let total=0;');
  let calls=0;
  const result=await runWorkbench({...init,source,mode:'edit',project_context:[],instruction:'Start with a total of 2.'},{
    request:async()=>++calls===1 ? tool('patch',{edits:[{old:'let total=0;',replacement:'let total=2;'}]},1)
      : choice({content:'Unable to check the candidate.'}),
    browserCheck:async (page)=>page===source ? report():{status:'unavailable',reason:'Browser deadline exceeded',errors:[],failedChecks:[]}
  });
  assert.equal(result.ok,false);
  assert.equal(result.source,undefined);
});

test('a reported undefined symbol gets source coordinates and preserves the automatically reproduced interaction',async()=>{
  const source=html('let amount=2;\ndocument.querySelector("#go").onclick=()=>{missingRate(amount);};');
  const visits=[];
  const result=await runWorkbench({...init,source,mode:'edit',project_context:[],instruction:'Uncaught ReferenceError: missingRate is not defined'}, {
    request:async body=>{
      if(reviewsPatch(body)) return choice({content:'{"valid":true}'});
      const {baseline,fault_excerpts}=JSON.parse(body.messages.find(m=>m.role==='user').content);
      assert.ok(baseline.static_findings.some(f=>f.symbol==='missingRate' && f.line===2));
      assert.match(fault_excerpts[0].source,/2: .*missingRate/);
      return tool('patch',{edits:[{old:'missingRate(amount);',replacement:'document.querySelector("#go").textContent=String(amount);'}]},1);
    },
    browserCheck:async (page,{checks,smokeStart})=>{
      visits.push(page===source?'original':'revised');
      if(page===source) {
        assert.equal(smokeStart,true);
        return {...report(['missingRate is not defined']),smokeSelector:'#go',smokeKey:'w',interactions:['#1 click #go','#2 hold body']};
      }
      assert.deepEqual(checks,[{selector:'#go',action:'click'},{selector:'body',action:'hold',value:'w',durationMs:450}]);
      return report();
    }
  });
  assert.equal(result.ok,true,result.reason);
  assert.deepEqual(visits,['original','revised']);
});

test('a reproduced exception redirects excessive browsing to a patch instead of rebuilding the test',async()=>{
  const source=html('const output=document.querySelector("#go");\noutput.onclick=()=>{reading=42;output.textContent=reading;};');
  let inspected=0;
  const result=await runWorkbench({...init,source,mode:'edit',project_context:[],instruction:'Uncaught ReferenceError: reading is not defined'},{
    request:async body=>{
      if(reviewsPatch(body)) return choice({content:'{"valid":true}'});
      if(body.tool_choice==='required') {
        assert.deepEqual(body.tools.map(t=>t.function.name),['patch']);
        return tool('patch',{edits:[{old:'reading=42;',replacement:'const reading=42;'}]},5);
      }
      return tool('read_lines',{start:1,lines:++inspected},inspected);
    },
    browserCheck:async (page,options)=>page===source
      ? {...report(['reading is not defined']),smokeSelector:'#go',interactions:['#1 click #go']}
      : (assert.deepEqual(options.checks,[{selector:'#go',action:'click'}]),report())
  });
  assert.equal(result.ok,true,result.reason);
  assert.equal(inspected,4);
  assert.match(result.source,/const reading=42/);
});

test('a stalled startup with a growing loop accepts only a browser-confirmed revision',async()=>{
  const source=html('const values=[1,2,3,4,5];\nfor(let i=1;i<values.length;i+=3){values[i*3]=0;}');
  const candidate=source.replace('i<values.length','i<5');
  const result=await runWorkbench({...init,source,mode:'edit',project_context:[],instruction:'Esta dando Invalid array length'}, {
    request:async body=>{
      if(reviewsPatch(body)) return choice({content:'{"valid":true}'});
      const {fault_excerpts}=JSON.parse(body.messages.find(m=>m.role==='user').content);
      assert.match(fault_excerpts[0].source,/2: for\(let i=1/);
      return tool('patch',{edits:[{old:'i<values.length',replacement:'i<5'}]},1);
    },
    browserCheck:async page=>page===source ? {...report(['Artifact startup stalled']),startupStalled:true} : report()
  });
  assert.deepEqual(result,{ok:true,source:candidate});
});

test('a repaired startup preserves the first interaction and reviews newly exposed exceptions',async()=>{
  const source=html('const values=[1,2,3,4,5];\nfor(let i=1;i<values.length;i+=3){values[i*3]=0;}\n'+
    'document.querySelector("#go").onclick=()=>{throw Error("Second exception");};');
  const ready=source.replace('i<values.length','i<5');
  let calls=0;
  const result=await runWorkbench({...init,source,mode:'edit',project_context:[],instruction:'Esta dando Invalid array length'}, {
    request:async body=>{
      if(reviewsPatch(body)) {
        const {baseline,previous_revision,candidate,earlier_repairs}=JSON.parse(body.messages[1].content);
        assert.ok(baseline.static_findings.some(f=>f.kind==='growing-loop-bound'));
        assert.deepEqual(previous_revision.errors,['Second exception']);
        assert.deepEqual(candidate.errors,[]);
        assert.deepEqual(earlier_repairs,[{before:'i<values.length',after:'i<5'}]);
        return choice({content:'{"valid":true}'});
      }
      return ++calls===1 ? tool('patch',{edits:[{old:'i<values.length',replacement:'i<5'}]},1)
        : tool('patch',{edits:[{old:'throw Error("Second exception");',replacement:'document.querySelector("#go").textContent="Ready";'}]},2);
    },
    browserCheck:async (page,{checks,smokeStart})=>{
      if(page===source) return {...report(['Artifact startup stalled']),startupStalled:true};
      if(page===ready) {
        assert.equal(smokeStart,true);
        return {...report(['Second exception']),smokeSelector:'#go',interactions:['#1 click #go']};
      }
      assert.deepEqual(checks,[{selector:'#go',action:'click'}]);
      return report();
    }
  });
  assert.equal(result.ok,true,result.reason);
  assert.match(result.source,/Ready/);
});

test('review of clean generated HTML does not call the model or rewrite the answer',async()=>{
  const source=html('document.querySelector("#go").onclick=e=>e.target.textContent="Done";');
  const result=await runWorkbench({...init,source,mode:'review',instruction:'Make a button that says Done after a click.'},{
    request: async ()=>assert.fail('The draft already exists and passes smoke checks'),
    browserCheck:async (page,{checks})=>{
      assert.equal(page,source);
      if(checks.length) assert.equal(checks[0].selector,'button#go:not(form button):not([form])');
      return report();
    }
  });
  assert.deepEqual(result,{ok:true,source});
});

test('new artifacts also catch runtime errors on their single startup control',async()=>{
  const source=html('document.querySelector("#go").onclick=()=>{throw Error("Only on click");};');
  const observations=[];
  const result=await runWorkbench({...init,source,mode:'review',instruction:'Make a button that responds to a click.'},{
    request:async body=>{
      assert.ok(body.messages.some(m=>m.role==='user' && m.content.includes('Only on click')));
      return tool('patch',{edits:[{old:'throw Error("Only on click");',replacement:'document.querySelector("#go").textContent="Ready";'}]},1);
    },
    browserCheck:async (page,{checks})=>{
      observations.push(checks);
      return {...report(checks.length && page===source ? ['Only on click'] : []),interactions:checks.map(c=>c.selector)};
    }
  });
  assert.ok(result.ok,result.reason);
  assert.deepEqual(observations.map(c=>c.length),[0,1,1]);
  assert.deepEqual(observations[1],observations[2]);
});

test('Pi runs real tool dispatch, recovers invalid arguments and rejects a regression before repairing',async()=>{
  const source=html('let enabled=true; document.querySelector("#go").onclick=()=>{ if(enabled) throw Error("Broken"); };');
  let calls=0;
  const browser=[];
  const screenshots=[];
  const result=await runWorkbench({...init,source,mode:'review',instruction:'Make a working button.'},{
    step:(label,screenshot)=>{ if(screenshot) screenshots.push([label,screenshot]); },
    request:async body=>{
      assert.ok(body.tools.some(t=>t.function.name==='patch'));
      calls++;
      if(calls===1)return tool('read_lines','{"start":',calls);
      if(calls===2) {
        assert.ok(body.messages.some(m=>m.role==='tool' && /Retry with one/.test(m.content)));
        return tool('patch',{edits:[{old:'throw Error("Broken");',replacement:'throw Error("Regression");'}]},calls);
      }
      if(calls===3)return tool('patch',{edits:[{old:'throw Error("Broken");',replacement:'enabled=false;'}]},calls);
      assert.fail('Should stop immediately after the test passes');
    },
    browserCheck:async (page,{checks})=>{
      assert.deepEqual(checks,[]);
      browser.push(page);
      const errors=page.includes('Error("Broken")')?['Uncaught Error: Broken']:
        page.includes('Error("Regression")')?['Uncaught Error: Regression','A second failure']:[];
      return {...report(errors),screenshotHash:String(browser.length),screenshot:{mimeType:'image/png',base64:String(browser.length)}};
    }
  });
  assert.equal(calls,3);
  assert.equal(browser.length,3);
  assert.deepEqual(screenshots.map(([,s])=>s.base64),['1','3']);
  assert.deepEqual(result,{ok:true,source:source.replace('throw Error("Broken");','enabled=false;')});
});

test('retired diagnostic-only requests cannot launch the coding agent',async()=>{
  const result=await runWorkbench({...init,source:html('let x=42;'),diagnostic:'TypeError: Original failure'},{
    request:()=>assert.fail('Do not infer on an unsupported request'),
    browserCheck:()=>assert.fail('Do not run the browser for an unsupported request')
  });
  assert.equal(result.ok,false);
  assert.ok(result.reason);
});

test('a rejected forced replay does not prevent the agent from inspecting the file again',async()=>{
  const source=html('document.querySelector("#go").onclick=e=>e.target.textContent="before";');
  const checks=[{selector:'#go',action:'click'},{selector:'#go',assert:'text',value:'after'}];
  let calls=0;
  const result=await runWorkbench({...init,source,mode:'edit',project_context:[],instruction:'Display after on click.'},{
    request:async body=>{
      if(!body.tools) return choice({content:'{"valid":true,"why":"Click verifies the label."}'});
      calls++;
      if(calls<=8) return tool('search',{query:'query'+calls},calls);
      if(calls===9) {
        assert.deepEqual(body.tools.map(t=>t.function.name),['set_test']);
        return tool('set_test',{checks:[{selector:'body',action:'hold'}]},calls);
      }
      if(calls===10) {
        assert.ok(body.tools.some(t=>t.function.name==='read_lines'));
        return tool('read_lines',{start:1,lines:1},calls);
      }
      if(calls===11) return tool('set_test',{checks},calls);
      if(calls===12) return tool('patch',{edits:[{old:'"before"',replacement:'"after"'}]},calls);
      assert.fail('The repaired revision should pass without further searching');
    },
    browserCheck:async (page,opts)=>report([],opts.checks.length && page===source?['#2 text #go: wrong label']:[])
  });
  assert.equal(result.ok,true,result.reason);
  assert.equal(result.source,source.replace('"before"','"after"'));
});

test('unavailable browser is never treated as passing a behavior test',async()=>{
  let calls=0;
  const result=await runWorkbench({...init,source:html(''),mode:'edit',instruction:'Make the button work.'},{
    request:async()=>{
      calls++;
      if(calls===1)return choice({content:'{"checks":[{"selector":"#go","assert":"visible"}]}'});
      return choice({content:'No verified result'});
    },
    browserCheck:async()=>({status:'unavailable',errors:[],failedChecks:[]})
  });
  assert.equal(result.ok,false);
});

test('recovery review reuses the behavior check witnessed on a failed edit',async()=>{
  const source=html('document.querySelector("#go").onclick=e=>e.target.textContent="before";');
  const checks=[{selector:'#go',action:'click'},{selector:'#go',assert:'text',value:'after'}];
  const first=await runWorkbench({...init,source,mode:'edit',instruction:'Display after on click.'},{
    request:async body=>choice({content:body.messages[0].content.startsWith('Propose one')
      ?JSON.stringify({checks}):'No verified change.'}),
    browserCheck:async()=>report([],['#2 text #go: wrong label'])
  });
  assert.equal(first.ok,false);
  assert.deepEqual(first.verification.checks,checks);
  const draft=source.replace('"before"','"after"');
  const recovered=await runWorkbench({...init,source:draft,mode:'review',instruction:'Display after on click.',
    recovery_review:true,verification:first.verification},{
    request:async()=>assert.fail('The replacement already passes the witnessed check'),
    browserCheck:async(page,opts)=>{
      assert.equal(page,draft);
      assert.deepEqual(opts.checks,checks);
      return report();
    }
  });
  assert.deepEqual(recovered,{ok:true,source:draft});
});

test('fallback gives follow-up context to the planner and applies a verified edit to the full file',async()=>{
  const source=html('document.querySelector("#go").onclick=e=>e.target.textContent="before";');
  const guidance='Use the existing callback: e.target.textContent="after";';
  const checks=[{selector:'#go',action:'click'},{selector:'body',action:'escape'},
    {selector:'#go',action:'click'},{selector:'#go',assert:'text',value:'after'}];
  let observed=0;
  const originalGoal='After resuming, show the right label.';
  const result=await runWorkbench({...init,source,mode:'edit',instruction:'Send the whole updated file.',
    apply_guidance:true,revision_guidance:guidance,project_context:[{role:'user',text:originalGoal}]}, {
    request:async body=>{
      if (body.messages[0].content.startsWith('Review the candidate')) {
        assert.equal(JSON.parse(body.messages[1].content).context[0].text,originalGoal);
        return choice({content:'{"valid":true}'});
      }
      assert.ok(body.messages.some(m=>m.role==='user' && m.content.includes('proposed_changes')));
      return observed<2 ? tool('set_test',{checks},1) : tool('patch',{edits:[{old:'"before"',replacement:'"after"'}]},2);
    },
    browserCheck:async(page,opts)=>{
      observed++;
      if (opts.checks.length) assert.deepEqual(opts.checks,checks);
      return report([],opts.checks.length && page===source?['#4 text #go: wrong label']:[]);
    }
  });
  assert.deepEqual(result,{ok:true,source:source.replace('"before"','"after"'),regression_checks:[{checks}]});
  assert.equal(observed,3);
});

test('a semantic review with limited browser coverage receives the original request, not just the follow-up',async()=>{
  const source=html('const view={label:"before"};\nconst control=document.querySelector("#go");\ncontrol.onclick=()=>{\n  control.textContent=view.label;\n};');
  const originalGoal='After resuming, show the right label.';
  const statuses=[];
  const result=await runWorkbench({...init,source,mode:'edit',instruction:'Send the whole updated file.',
    project_context:[{role:'user',text:originalGoal}]}, {
    request:async body=>{
      const system=body.messages[0].content;
      if (system.startsWith('Review the candidate')) return choice({content:'{"valid":false,"why":"Needs a reproducible browser interaction"}'});
      if (reviewsPatch(body)) {
        const report=JSON.parse(body.messages[1].content);
        assert.equal(report.context[0].text,originalGoal);
        assert.deepEqual(report.edits,[{before:'label:"before"',after:'label:"after"'}]);
        assert.ok(report.candidate_references.some(window=>window.includes('control.onclick=()=>{') && window.includes('control.textContent=view.label;')));
        return choice({content:'{"valid":true}'});
      }
      return body.messages.some(m=>m.role==='tool') ? tool('patch',{edits:[{old:'label:"before"',replacement:'label:"after"'}]},2)
        : tool('set_test',{checks:[{selector:'#go',assert:'visible'}]},1);
    },
    browserCheck:async(_page,{checks})=>report([],checks.length?['#1 visible #go: incorrect control']:[]),
    step:status=>statuses.push(status)
  });
  assert.deepEqual(result,{ok:true,source:source.replace('"before"','"after"')});
  assert.ok(statuses.includes('A prévia executou. O comportamento pedido não foi comprovado.'));
});

test('a late replay drives the character and verifies the same symptom before and after the patch',
  {skip:process.platform!=='win32'||process.arch!=='x64'}, async()=>{
  const source=html(`const actor={active:false,x:0};
document.querySelector('#go').onclick=(e)=>{actor.active=true;e.target.textContent='Ready';};
document.addEventListener('keydown', (e)=>{if(actor.active && e.key==='w') actor.x+=actor.speed;});`);
  const click={selector:'#go',action:'click'}, steps=[click,{selector:'body',action:'hold',value:'w',durationMs:200},
    {selector:'#go',assert:'text',value:'Ready'}];
  const assertions=[{path:'actor.x',op:'finite'}];
  const originalState=[], statuses=[];
  let calls=0, plans=0;
  const result=await runWorkbench({...init,source,mode:'edit',project_context:[],instruction:'The character disappears when moving. Fix movement.'},{
    request:async body=>{
      const system=body.messages[0].content;
      if(system.startsWith('Design a browser replay')) {
        plans++;
        return choice({content:JSON.stringify({checks:steps,assertions})});
      }
      if(system.startsWith('Review the candidate')) {
        const {observed_original}=JSON.parse(body.messages[1].content);
        assert.ok(observed_original.checks.some(c=>c.includes('actual: NaN')));
        assert.ok(observed_original.interactions.some(action=>action.includes('hold body')));
        return choice({content:'{"valid":true,"why":"Movement reaches the character but makes the position invalid."}'});
      }
      if(reviewsPatch(body)) return choice({content:'{"valid":true}'});
      if(++calls===1) return tool('set_test',{checks:[click,{selector:'#go',assert:'visible'}]},1);
      if(calls===2) return tool('patch',{edits:[{old:'active:false,x:0',replacement:'active:false,x:0,speed:2'}]},2);
      assert.fail('A verified revision should finish');
    },
    browserCheck:async(page,options)=>{
      const r=await runBrowserCheck(page,options);
      if(options.checks.some(c=>c.action==='hold')) originalState.push(r.status);
      return r;
    },
    step:status=>statuses.push(status)
  });
  assert.equal(result.ok,true,result.reason);
  assert.equal(plans,1);
  assert.deepEqual(originalState,['failed','passed']);
  assert.ok(statuses.includes('Falha reproduzida no navegador com a versão original.'));
  assert.ok(!statuses.some(s=>s.includes('não foi comprovado')));
});

test('a cosmetic patch cannot pass once a late replay reproduces the requested failure',async()=>{
  const source=html('document.querySelector("#go").onclick=e=>e.target.textContent="before";');
  const click={selector:'#go',action:'click'}, steps=[click,{selector:'#go',assert:'text',value:'fixed'}];
  let calls=0, replays=0;
  const result=await runWorkbench({...init,source,mode:'edit',project_context:[],instruction:'Display fixed after a click.'},{
    request:async body=>{
      const system=body.messages[0].content;
      if(system.startsWith('Design a browser replay')) return choice({content:JSON.stringify({checks:steps})});
      if(system.startsWith('Review the candidate')||reviewsPatch(body)) return choice({content:'{"valid":true}'});
      if(++calls===1) return tool('set_test',{checks:[click,{selector:'#go',assert:'visible'}]},1);
      if(calls===2) return tool('patch',{edits:[{old:'>Go<',replacement:'>Start<'}]},2);
      if(calls===3) {
        assert.match(body.messages.at(-1).content,/same replay still fails/);
        return tool('patch',{edits:[{old:'"before"',replacement:'"fixed"'}]},3);
      }
      assert.fail('A verified revision should finish');
    },
    browserCheck:async(page,{checks})=>{
      const replay=checks.some(c=>c.assert==='text');
      replays+=Number(replay);
      return {...report([],replay && !page.includes('"fixed"')?['#2 text #go: observed before']:[]),
        interactions:checks.filter(c=>c.action).map(c=>c.action)};
    }
  });
  assert.deepEqual(result,{ok:true,source:source.replace('"before"','"fixed"'),regression_checks:[{checks:steps}]});
  assert.equal(replays,3);
});

test('DOM selectors receive corrective feedback before an invalid state probe runs',async()=>{
  const source=html('document.querySelector("#go").onclick=e=>e.target.textContent="before";');
  const click={selector:'#go',action:'click'};
  let calls=0, browserCalls=0;
  const result=await runWorkbench({...init,source,mode:'edit',project_context:[],instruction:'Display after on click.'},{
    request:async body=>{
      if(body.messages[0].content.startsWith('Review the candidate')) return choice({content:'{"valid":true}'});
      if(++calls===1) return tool('set_test',{checks:[click],assertions:[{path:'#go',op:'eq',value:true}]},1);
      if(calls===2) {
        assert.match(body.messages.at(-1).content,/CSS selectors belong in checks/);
        return tool('set_test',{checks:[click,{selector:'#go',assert:'text',value:'after'}]},2);
      }
      return tool('patch',{edits:[{old:'"before"',replacement:'"after"'}]},3);
    },
    browserCheck:async (page,{checks})=>{
      browserCalls++;
      return report([],checks.length && page===source?['#2 text #go: wrong label']:[]);
    }
  });
  assert.equal(result.ok,true,result.reason);
  assert.equal(browserCalls,3);
});

test('optional font substitution is limited to the offline test copy',()=>{
  const source='<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Rye"><link rel="stylesheet" href="https://example.com/app.css">';
  assert.equal(offlinePreview(source,{}).html,source);
  assert.equal(offlinePreview(source,{optionalOfflineFonts:true}).html,
    '<link rel="stylesheet" href="https://example.com/app.css">');
});

test('follow-up tests reject false witnesses and allow a fourth distinct revision',async()=>{
  const source=html('document.querySelector("#go").onclick=e=>e.target.textContent="first";');
  let attempt=0, planning=0;
  const result=await runWorkbench({...init,source,mode:'edit',project_context:[{role:'user',text:'Create one button.'}],
    instruction:'After clicking it, show a confirmation.'},{
    request:async body=>{
      if(body.messages[0].content.startsWith('Review the candidate')) {
        return choice({content:planning===1?'{"valid":false,"why":"Visibility alone does not show the confirmation."}':'{"valid":true}'});
      }
      if(planning<2) {
        planning++;
        return tool('set_test',{checks:[{selector:'#go',action:'click'},
          planning===1?{selector:'#go',assert:'visible'}:{selector:'#go',assert:'text',value:'confirmed'}]},planning);
      }
      const old=attempt===0?'first':'attempt'+attempt;
      attempt++;
      return tool('patch',{edits:[{old:'"'+old+'"', replacement:attempt===4?'"confirmed"':'"attempt'+attempt+'"'}]},attempt+10);
    },
    browserCheck:async (page,{checks})=>report([],checks.some(c=>c.assert && !page.includes('"confirmed"'))
      ? [`#2 ${checks[1].assert} #go: observed wrong result`] : [])
  });
  assert.equal(result.ok,true,result.reason);
  assert.equal(planning,2);
  assert.equal(attempt,4);
  assert.match(result.source,/confirmed/);
});

test('state probes only admit same-script declared roots and primitive fields',()=>{
  const page=html('const actor={point:{y:0}};');
  const setup=[{path:'actor.point.y',value:2}];
  const checks=[{path:'actor.point.y',op:'gte',value:1}];
  assert.match(stateProbe(page,setup,checks),/neve-state-check-/);
  assert.doesNotMatch(page,/neve-state-check-/);
  for(const path of ['window.location','actor.constructor.prototype','actor.point.y+1','actor["point"]'])
    assert.throws(()=>stateProbe(page,setup,[{path,op:'gte',value:1}]),/probe|declared/);
  assert.throws(()=>stateProbe(page,[{path:'actor.point',value:{y:3}}],checks),/setup value/);
});
