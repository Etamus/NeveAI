'use strict';
const API = 'https://api.github.com/repos/Etamus/NeveAI/releases/latest';
const version = document.getElementById('version');
const status = document.getElementById('download-status');
const buttons = Array.from(document.querySelectorAll('[data-download]'));
const texts = {
 pt: {},
 en: {
 navFeatures:'Features', navInstall:'Installation',
 release:'Latest stable release', headline:'Your intelligence.<br><span>Your computer.</span>',
 lead:'Chat, create and work with local artificial intelligence. NeveAI brings AI models and tools to your own computer, with privacy at the core.',
 downloadWin:'Download for Windows', downloadMac:'Download for macOS', zipLabel:'ZIP package',
 downloadNote:'The same file for both systems, directly from GitHub.',
 visualCaption:'Local artificial intelligence',
 featuresTitle:'AI that fits your everyday life.', featuresIntro:'Explore local AI without relying on a cloud service for every conversation.',
 feature1Title:'On your computer',feature1:'Run language models locally and keep control of your data.',
 feature2Title:'Chat and get things done',feature2:'Analyze documents, organize conversations and explore compatible AI models.',
 feature3Title:'Create your way',feature3:'Try local image, music and 3D model generation, depending on your hardware.',
 installTitle:'Get started in a few steps.',installIntro:'Download the ZIP, extract the entire folder and follow the instructions for your system. Installation requires internet access to download dependencies.',
 windowsReq:'Python 3.11 or 3.12 on PATH. Node.js 18+ (optional).',
 stepExtract:'Extract the entire ZIP into a folder.',
 winStep2:'Inside the folder, open <code>instalar.bat</code> and click <strong>Instalar</strong> (Install).',
 winStep3:'When complete, click <strong>Iniciar</strong> (Start). Next time, open <code>iniciar.bat</code>.',
 macReq:'Recommended: Apple Silicon and macOS 14 or later.',
 macStep2:'In the <code>macos</code> folder, open <strong>Instalar Neve.app</strong> or <code>instalar.command</code>.',
 macStep3:'Click <strong>Instalar / Reparar</strong> (Install / Repair). Then open <strong>Iniciar Neve.app</strong> or <code>iniciar.command</code>.',
 macHelp:'Installer not opening?',macHelpText:'Open Terminal in the root project folder and run <code>bash macos/instalar.command</code>. See the official guide for details.',
 compatibility:'Feature availability depends on your operating system, models and hardware. Video generation and code interpretation are not available on macOS in the current release.',
 windowsDocs:'Official Windows guide',macDocs:'Official macOS guide',support:'Support on GitHub',
 copyright:'© 2026 Mateus Lopes. NeveAI project.',releaseNotes:'Release notes'
 }
};
document.querySelectorAll('[data-t]').forEach(el=>{texts.pt[el.dataset.t]=el.innerHTML});
let language='pt';
let state='idle', releaseTag='';
let pending=false;
let activeButton=null;
const message = {
 pt:{idle:texts.pt.downloadNote,loading:'Consultando a versão mais recente no GitHub…',success:'Download solicitado: {tag}. Confira os downloads do navegador.',error:'Não foi possível consultar a última versão. Tente novamente em instantes.',unknown:'Não foi possível verificar a versão'},
 en:{idle:texts.en.downloadNote,loading:'Checking the latest release on GitHub…',success:'Download requested: {tag}. Check your browser downloads.',error:'Could not check the latest release. Please try again shortly.',unknown:'Could not verify version'}
};
function updateStatus(){
 const text=message[language][state].replace('{tag}',releaseTag);
 const style=state==='error'?' error':state==='success'?' success':'';
 status.textContent=text;status.className='download-status'+style;
 document.querySelectorAll('.install-status').forEach(el=>{const active=activeButton&&activeButton.nextElementSibling===el;el.hidden=!active;el.textContent=active?text:'';el.className='install-status download-status'+style});
}
function setLanguage(lang){
 language=lang==='en'?'en':'pt';document.documentElement.lang=language==='pt'?'pt-BR':'en';
 document.title=language==='pt'?'NeveAI — Download para Windows e macOS':'NeveAI — Download for Windows and macOS';
 document.querySelectorAll('[data-t]').forEach(el=>{const t=texts[language][el.dataset.t];if(t!==undefined)el.innerHTML=t});
 document.querySelectorAll('.language button').forEach(btn=>btn.setAttribute('aria-pressed',String(btn.id==='lang-'+language)));
 updateStatus();try{localStorage.setItem('neve-lang',language)}catch{}
}
document.querySelectorAll('.language button').forEach(btn=>btn.addEventListener('click',()=>setLanguage(btn.id.slice(-2))));
try{setLanguage(localStorage.getItem('neve-lang')||'pt')}catch{setLanguage('pt')}
async function latestRelease(){
 const controller=new AbortController();const timer=setTimeout(()=>controller.abort(),12000);
 try{
  const r=await fetch(API,{cache:'no-store',signal:controller.signal,headers:{Accept:'application/vnd.github+json'}});
  if(!r.ok)throw new Error('GitHub '+r.status);
  const release=await r.json();
  if(typeof release.tag_name!=='string'||!release.tag_name.trim()||release.draft||release.prerelease)throw new Error('Invalid release');
  const url=new URL(release.zipball_url);
  if(url.protocol!=='https:'||url.hostname!=='api.github.com'||!url.pathname.toLowerCase().startsWith('/repos/etamus/neveai/zipball/'))throw new Error('Invalid ZIP URL');
  return {tag:release.tag_name,url:url.href};
 }finally{clearTimeout(timer)}
}
async function downloadLatest(event){
 if(pending)return;
 pending=true;activeButton=event.currentTarget;state='loading';updateStatus();buttons.forEach(b=>b.disabled=true);
 try{
  const release=await latestRelease();releaseTag=release.tag;version.textContent=release.tag;
  // The ZIP endpoint responds with a redirect to the release archive, not a web page.
  // The attachment is served by GitHub itself; this site never proxies the installer.
  state='success';updateStatus();
  window.location.assign(release.url);
 }catch{state='error';updateStatus()}
 finally{pending=false;buttons.forEach(b=>b.disabled=false)}
}
buttons.forEach(btn=>btn.addEventListener('click',downloadLatest));
latestRelease().then(release=>{version.textContent=release.tag}).catch(()=>{version.textContent='—';version.title=message[language].unknown});
