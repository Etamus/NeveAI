'use strict';
const API = 'https://api.github.com/repos/Etamus/NeveAI/releases/latest';
const version = document.getElementById('version');
const releaseInfo = document.getElementById('release-info');
const buttons = Array.from(document.querySelectorAll('[data-download]'));
const texts = {
 pt: {},
 en: {
 navFeatures:'Features', navInstall:'Installation',
 headline:'Your AI.<br><span>Your rules.</span>',
 lead:'Chat, create and turn ideas into reality with AI that runs on your computer. More privacy, more autonomy, less reliance on the cloud.',
 downloadWin:'Download for Windows', downloadMac:'Download for macOS', zipLabel:'ZIP package',
 featuresTitle:'More than a chat. A world of possibilities.', featuresIntro:'Keep your AI tools in one place, with the freedom to choose how you use each model.',
 feature1Title:'Privacy by design',feature1:'Run language models directly on your machine and stay in control of your data.',
 feature2Title:'From file to answer',feature2:'Chat with models, analyze documents and organize ideas and projects in one space.',
 feature3Title:'Create beyond text',feature3:'Bring ideas to life with local image, music and 3D model generation, depending on your hardware.',
 installTitle:'Install. Launch. Explore.',installIntro:'Download the ZIP, extract the entire folder and follow the instructions for your system. Installation requires internet access to download dependencies.',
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
let pending=false;
const messages = {
 pt:{error:'Não foi possível consultar a última versão. Tente novamente.',previewAlt:'Ilustração conceitual de um processador, representando a inteligência artificial local'},
 en:{error:'Could not check the latest release. Please try again.',previewAlt:'Conceptual illustration of a processor representing local artificial intelligence'}
};
function showVersion(tag){version.textContent=tag;releaseInfo.hidden=false;}
function setLanguage(lang){
 language=lang==='en'?'en':'pt';document.documentElement.lang=language==='pt'?'pt-BR':'en';
 document.title=language==='pt'?'NeveAI — Download para Windows e macOS':'NeveAI — Download for Windows and macOS';
 document.querySelectorAll('[data-t]').forEach(el=>{const t=texts[language][el.dataset.t];if(t!==undefined)el.innerHTML=t});
 document.querySelectorAll('.language button').forEach(btn=>btn.setAttribute('aria-pressed',String(btn.id==='lang-'+language)));
 document.querySelectorAll('[data-alt]').forEach(el=>{el.setAttribute(el.tagName==='IMG'?'alt':'aria-label',messages[language][el.dataset.alt])});
 try{localStorage.setItem('neve-lang',language)}catch{}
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
async function downloadLatest(){
 if(pending)return;
 pending=true;buttons.forEach(b=>b.disabled=true);
 try{
  const release=await latestRelease();showVersion(release.tag);
  // GitHub returns the ZIP attachment directly. No intermediary page.
  window.location.assign(release.url);
 }catch{window.alert(messages[language].error)}
 finally{pending=false;buttons.forEach(b=>b.disabled=false)}
}
buttons.forEach(btn=>btn.addEventListener('click',downloadLatest));
latestRelease().then(release=>showVersion(release.tag)).catch(()=>{releaseInfo.hidden=true});
