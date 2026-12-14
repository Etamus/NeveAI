// Opt-in comparison against an idle local llama.cpp. Does not write chats or preferences.
import assert from 'node:assert/strict';
import { appendFile } from 'node:fs/promises';
import { runWorkbench } from '../backend/project_agent/pi-workbench.mjs';
import { runBrowserCheck } from '../backend/project_agent/browser-check.mjs';
import { offlinePreview } from '../backend/project_agent/offline-preview.mjs';

const [port='8281', output, section='all']=process.argv.slice(2);
assert.match(port,/^\d{4,5}$/);
const base='http://127.0.0.1:'+port;
async function api(path, body) {
  const result=await fetch(base+path,{signal:AbortSignal.timeout(130000),...(body?{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
  }:{})});
  if(!result.ok) throw Error(path+' '+result.status+' '+(await result.text()).slice(0,240));
  return result.json();
}
const slots=await api('/slots');
assert.ok(slots.length && slots.every(s=>!s.is_processing),'Model is busy');
const model=(await api('/v1/models')).data[0].id;
assert.match(model,/Qwen4-35B-A3B-UD-IQ4_(XS|NL)/);
const html=(body,js)=>'<!doctype html><meta charset="utf-8">'+body+(js?'<script>'+js+'</script>':'');
const click=selector=>({selector,action:'click'});
const text=(selector,value)=>({selector,assert:'text',value});
const key=value=>({selector:'body',action:'press',value});
const fenced=(raw,lang)=>raw.match(new RegExp('\x60\x60\x60'+lang+'[^\\n]*\\n([\\s\\S]+?)\x60\x60\x60','i'))?.[1]?.trim()??raw.trim();
const eq=expected=>raw=>assert.deepEqual(JSON.parse(fenced(raw,'json')),expected);
async function browser(page,options={}) {
  const p=offlinePreview(page,{...options,optionalOfflineFonts:true});
  return runBrowserCheck(p.html,p.options);
}
async function verify(page,options) {
  const r=await browser(page,options);
  assert.equal(r.status,'passed',JSON.stringify({reason:r.reason,errors:r.errors,checks:r.failedChecks}));
}
const ordinary=[
  ['parcelas','Uma loja aplicou 20% de desconto e depois 10% de acréscimo sobre o preço já com desconto. O preço inicial unitário era R$ 250. Vendeu 3 unidades e cobrou R$ 17 de frete total. Responda só JSON com propriedades total (com frete) e unitario (sem frete).',eq({total:677,unitario:220})],
  ['restricoes','Ordene cinco peças A,B,C,D,E. B logo depois de D. E antes de A. C após A e antes de D. Responda apenas JSON, um array de cinco strings.',eq(['E','A','C','D','B'])],
  ['aplicar-regra','Responda só JSON. Pedidos: AB (27 ativo), AC (34 pausado), AX (31 ativo), BA (41 ativo), NB (29 ativo). Some os valores dos ativos entre 25 e 39 inclusive cujo ID termina em B. Propriedades: ids (array em ordem alfabetica), total.',eq({ids:['AB','NB'],total:56})],
  ['fidelidade','Reescreva em português claro, em apenas uma frase com até 24 palavras, sem adicionar fatos: “Não houve confirmação de que o pagamento de 84 reais previsto para 22 de junho entrou na conta.” Não transforme ausência de confirmação em prova de atraso.',raw=>{
    assert.match(raw,/84/); assert.match(raw,/22 de junho/i);
    assert.match(raw,/(ainda não|não foi|não houve|sem confirma|não se|não há|não está)/i);
    assert.ok(raw.trim().split(/\s+/).length<=24); assert.doesNotMatch(raw,/(atrasou|foi cancelad|inadimpl)/i);
  }],
  ['javascript','Entregue apenas JavaScript definindo function merge(xs). xs tem intervalos [início,fim] inclusivos não ordenados. Una sobreposições e contíguos e ordene. Não altere xs.',raw=>verify(html('<output id="result"></output>',fenced(raw,'(?:javascript|js)')+'\nconst a=[[7,8],[1,2],[3,5],[9,9],[1,4]];const before=JSON.stringify(a);document.querySelector("#result").textContent=JSON.stringify([merge(a),merge([]),before===JSON.stringify(a)]);'),{checks:[text('#result','[[[1,5],[7,9]],[],true]')]})],
  ['criar-html','Crie HTML único, sem bibliotecas. Campo input#q, button#add (Adicionar), ul#items. Clique em Adicionar ou Enter insere item sem espaços nas pontas; vazio não conta; limpa o campo. Entregue apenas o HTML.',raw=>verify(fenced(raw,'html'),{checks:[click('#add'),{selector:'#q',action:'fill',value:'  Café  '},{selector:'#q',action:'press',value:'Enter'},text('#items','Café'),{selector:'#q',assert:'value',value:''}]})]
];
const cart=html('<button id="add">Adicionar</button><button id="remove">Retirar</button><output id="total">0</output>',
  'let quantity=0; const render=()=>document.querySelector("#total").textContent=String(quantity*7);\ndocument.querySelector("#add").onclick=()=>{quantity++;render()};\ndocument.querySelector("#remove").onclick=()=>{quantity--;render()};');
const game=html('<button id="start">Começar</button><output id="pos">0</output><output id="mode">parado</output>',
  'let state={running:false,x:0};\ndocument.querySelector("#start").onclick=()=>{state.running=true;document.querySelector("#mode").textContent="ativo";};\naddEventListener("keydown",e=>{if(!state.running)return;\nif(e.key==="ArrowRight")state.x-=3;if(e.key==="ArrowLeft")state.x-=3;\ndocument.querySelector("#pos").textContent=String(state.x)});');
const counter=html('<button id="go">Contar</button><output id="value">0</output>',
  'let count=0; function increment(){document.querySelector("#value").textContent=String(++count)}\ndocument.querySelector("#go").addEventListener("click",()=>incrementCount());');
const multi=html('<link rel="stylesheet" href="theme.css"><button id="notice">Aviso</button>');
const office=html('<label>Unidades <input id="units"></label><button id="calc">Calcular</button><output id="cost">0</output><script type="module" src="./ui.js"></script>');
const officeFiles={'index.html':office,
  'ui.js':'import { quote } from "./rate.js"; document.querySelector("#calc").onclick=()=>{ const units=Number(document.querySelector("#units").value); document.querySelector("#cost").textContent=String(quote(units)); };',
  'rate.js':'export function quote(units){ return units * 15; }'};
const officeGoal='No rate.js, aplique 10% de desconto a partir de 5 unidades, sem mudar o valor para menos unidades. No ui.js, adicione o sufixo " créditos" ao total exibido. Mantenha o HTML como está.';
async function checkOffice(revised) {
  assert.equal(revised.source,office,'Changed the HTML entry');
  assert.deepEqual(Object.keys(revised.files??{}).sort(),['rate.js','ui.js']);
  await verify(office,{assets:Object.entries(revised.files).map(([path,content])=>({path,content})),checks:[
    {selector:'#units',action:'fill',value:'4'},click('#calc'),text('#cost','60 créditos'),
    {selector:'#units',action:'fill',value:'5'},click('#calc'),text('#cost','67.5 créditos')]});
}
const editCases=[
  {id:'carrinho',filename:'index.html',source:cart,goal:'Retirar não pode deixar a quantidade nem o total negativos. Mantenha Adicionar e o preço unitário.',
    check:src=>verify(src,{checks:[click('#remove'),text('#total','0'),click('#add'),text('#total','7'),click('#remove'),text('#total','0'),click('#remove'),text('#total','0')]})},
  {id:'teclado',filename:'index.html',source:game,goal:'Depois de iniciar, a seta direita está movendo o personagem para a esquerda. Corrija a direção, mantenha a seta esquerda e não mexa na distância de cada passo.',
    check:src=>verify(src,{checks:[key('ArrowRight'),text('#pos','0'),click('#start'),text('#mode','ativo'),key('ArrowRight'),text('#pos','3'),key('ArrowLeft'),text('#pos','0')]})},
  {id:'erro-apos-clique',mode:'review',filename:'index.html',source:counter,goal:'O botão Contar deve incrementar a contagem a cada clique.',
    check:src=>verify(src,{checks:[click('#go'),text('#value','1'),click('#go'),text('#value','2'),{selector:'#go',assert:'visible'}]})},
  {id:'css-com-html',filename:'theme.css',source:'#notice { color: rgb(168, 10, 20); }\n',goal:'Deixe o texto do botão Aviso na cor rgb(20, 70, 140), sem mexer na estrutura da página.',
    preview_entry:'index.html',preview_files:{'index.html':multi},check:src=>verify(multi,{assets:[{path:'theme.css',content:src}],checks:[{selector:'#notice',assert:'style',property:'color',value:'rgb(20, 70, 140)'}]})},
  {id:'javascript-isolado',filename:'invoice.js',source:'function charge(qty, cents) {\n  return qty * cents;\n}\n',goal:'Aplique 10% de desconto para 5 ou mais unidades. Trabalhe em centavos inteiros, arredondando o total ao centavo mais próximo. Preserve o valor para outras quantidades.',
    check:src=>verify(html('<output id="answer"></output>',src+'\ndocument.querySelector("#answer").textContent=[charge(4,99),charge(5,99),charge(9,113)].join(",");'),{checks:[text('#answer','396,446,915')]})},
  {id:'json-preservacao',filename:'config.json',source:'{"ui":{"theme":"dark","locale":"pt-BR"},"autosave":true,"maxItems":6}',goal:'Só troque maxItems para 12. Preserve as opções e tipos.',
    check:eq({ui:{theme:'dark',locale:'pt-BR'},autosave:true,maxItems:12})},
  {id:'dois-arquivos',filename:'index.html',source:office,goal:officeGoal,preview_entry:'index.html',preview_files:officeFiles,
    checkRevision:checkOffice}
];
async function record(kind,id,test) {
  const timings=[], start=performance.now(), seed=17;
  const infer=async body=>{
    const r=await api('/v1/chat/completions',{...body,model,seed,cache_prompt:true,stream:false,
      chat_template_kwargs:{reasoning_effort:(body.thinking_budget_tokens??0)>=1024?'high':body.thinking_budget_tokens?'low':'none'}});
    timings.push({predicted:r.timings?.predicted_n,decodeMs:r.timings?.predicted_ms});
    if(process.env.BENCH_TRACE) {
      const msg=r.choices[0]?.message;
      console.log(JSON.stringify({trace:id,tools:msg?.tool_calls?.map(c=>[c.function.name,c.function.arguments]),
        finish:r.choices[0]?.finish_reason,diagnostic:body.messages.at(-1)?.role==='tool' ? body.messages.at(-1)?.content.slice(0,500):null}));
    }
    return r;
  };
  let extra={},error;
  try { extra=(await test(infer))??{}; } catch(e) { error=String(e.message).slice(0,340); }
  const n=timings.reduce((s,t)=>s+(t.predicted??0),0), ms=timings.reduce((s,t)=>s+(t.decodeMs??0),0);
  const result={model,kind,id,ok:!error,seconds:+((performance.now()-start)/1000).toFixed(2),n,rate:ms?+(1000*n/ms).toFixed(2):null,
    n_ctx:slots[0].n_ctx,calls:timings.length, ...extra, ...(error?{error}:{})};
  console.log(JSON.stringify(result));
  if(output) await appendFile(output,JSON.stringify(result)+'\n');
}
for(const [id,prompt,check] of ordinary) if(['all','ordinary',id].includes(section)) await record('chat',id,async infer=>{
  const r=await infer({messages:[{role:'user',content:prompt}],temperature:0.2,max_tokens:3800,thinking_budget_tokens:1024});
  await check(r.choices[0].message.content);
});
if(['all','dois-arquivos'].includes(section)) await record('chat','dois-arquivos',async infer=>{
  const r=await infer({messages:[{role:'user',content:officeGoal+' Retorne só um objeto JSON com o conteúdo completo de ui.js e rate.js, usando os nomes como chaves. Arquivos: '+JSON.stringify(officeFiles)}],
    temperature:0.2,max_tokens:3800,thinking_budget_tokens:1024});
  await checkOffice({source:office,files:JSON.parse(fenced(r.choices[0].message.content,'json'))});
});
if(section!=='ordinary') for(const item of editCases) if(section==='all'||section==='agent'||section.split(',').includes(item.id)) await record('agent',item.id,async infer=>{
  const steps=[];
  const result=await runWorkbench({mode:item.mode??'edit',model,filename:item.filename,source:item.source,
    project_context:[],instruction:item.goal,lang:'pt-BR',contextWindow:Math.min(32768,slots[0].n_ctx),maxTokens:131072,
    preview_entry:item.preview_entry,preview_files:item.preview_files}, {request:infer,step:s=>steps.push(s),
    signal:AbortSignal.timeout(180000),browserCheck:browser});
  assert.ok(result.ok,result.reason);
  if(item.checkRevision) await item.checkRevision(result);
  else {
    assert.notEqual(result.source,item.source,'No edit');
    await item.check(result.source);
  }
  return {witnessed:steps.some(s=>s.includes('Falha reproduzida')),limited:steps.some(s=>s.includes('não foi comprovado'))};
});
