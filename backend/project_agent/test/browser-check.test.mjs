import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import test from 'node:test';
import { runBrowserCheck as check } from '../browser-check.mjs';
import { stateProbe, sceneProbe, resetPlacements, placementReport } from '../state-probe.mjs';
import { offlinePreview } from '../offline-preview.mjs';
import { visualChanges } from '../visual-edit.mjs';

const windows = { skip: process.platform !== 'win32' || process.arch !== 'x64' };
const png = r => {
	assert.ok(r.screenshot, r.reason);
	const bytes = Buffer.from(r.screenshot.base64, 'base64');
	assert.equal(bytes.readUInt32BE(16), 960);
	assert.equal(bytes.readUInt32BE(20), 640);
	assert.equal(r.screenshotHash, createHash('sha256').update(bytes).digest('hex'));
};
const passed = r => assert.equal(r.status, 'passed', [r.reason, ...r.errors, ...r.failedChecks].join('\n'));

test('offline import map boots the exact Three.js build and runs a control using its addons',windows,async()=>{
	const source = '<script type="importmap">{"imports":{"three":"https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js",'
		+'"three/addons/":"https://cdn.jsdelivr.net/npm/three@0.160.0/examples/jsm/"}}</script>'
		+'<button id="run">Start</button><output id="result"></output><canvas id="view"></canvas><script type="module">'
		+'import { REVISION, PerspectiveCamera } from "three";'
		+'import { OrbitControls } from "three/addons/controls/OrbitControls.js";'
		+'import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";'
		+'const controls=new OrbitControls(new PerspectiveCamera(),document.querySelector("#view"));'
		+'document.querySelector("#run").onclick=()=>{document.querySelector("#result").value=REVISION+":"+'
		+'(controls.target.isVector3&&new RoundedBoxGeometry().isBufferGeometry)+":"+navigator.onLine;};</script>';
	const {html,options}=offlinePreview(source,{checks:[{selector:'#run',action:'click'},
		{selector:'#result',assert:'text',value:'160:true:false'}]});
	passed(await check(html,options));
});

test('browser inspection reports the control revealed by a click and the exception from the next action',windows,async()=>{
	const result=await check('<button id="start" onclick="document.querySelector(\'#next\').hidden=false">Start</button>'+
		'<button id="next" hidden onclick="throw Error(\'after action\')">Next</button>',{observe:true,
		checks:[{selector:'#start',action:'click'},{selector:'#next',action:'click'}]});
	assert.equal(result.status,'failed');
	const [first,second]=result.observations.trace;
	assert.equal(first.hit_before.hit,'button#start');
	assert.equal(first.shown[0].selector,'#next');
	assert.ok(second.errors.includes('after action'));
	assert.equal(result.observations.playwright.filter(e=>e.method==='click').length,2);
});

test('text remains exact and contains checks nonempty fragments independently',windows,async()=>{
	const page='<section>First item and second item</section>';
	const probe=(op,value)=>({selector:'section',assert:op,value,timeoutMs:200});
	const result=await check(page,{checks:[probe('contains','second item'),probe('text','second item'),probe('contains','missing')]});
	assert.equal(result.failedChecks.length,2);
	assert.match(result.failedChecks[0],/^#2 text/);
	assert.match(result.failedChecks[1],/^#3 contains/);
	assert.equal((await check(page,{checks:[probe('contains',' ')]})).status,'failed');
});

test('a long interaction keeps repeated clicks and the final assertion',windows,async()=>{
	const checks=Array.from({length:17},()=>({action:'click',selector:'#inc'}));
	checks.push({selector:'#inc',assert:'text',value:'17'});
	const result=await check('<button id="inc" onclick="this.textContent=Number(this.textContent)+1">0</button>',{checks,observe:true});
	passed(result);
	assert.equal(result.interactions.length,17);
	assert.equal(result.observations.trace.length,17);
});

test('rejects unsafe or oversized input without producing browser evidence', async () => {
	for (const c of [{ action: 'evaluate', selector: 'body' }, { assert: 'style', property: 'background-image', value: 'none', selector: 'p' },
		{action:'click',selector:'p',timeoutMs:4001},
		{ action: 'click', selector: 'body >> nth=0' }, { action: 'press', selector: 'p', value: 'Alt+F4' },
		{action:'move_pointer',selector:'body',dx:321,dy:0}, {action:'move_pointer',selector:'button',dx:20,dy:0},
		{action:'move_pointer',selector:'body',dx:0,dy:0}]) {
		const r = await check('<p>x', { checks: [c] });
		assert.equal(r.failedChecks.length, 1);
		assert.equal(r.screenshot, null);
	}
	for (const opts of [{ assets: [{ path: '../secret.js', content: '' }] }, { checks: Array(17).fill({}) },
		{ entryPath: 'file:///x.html' }, { assets: [{ path: 'x.css', content: 'x'.repeat(4 * 1024 ** 2) }] }])
		assert.equal((await check('<p>', opts)).status, 'failed');
	assert.equal((await check('<p>', { signal: AbortSignal.abort() })).status, 'unavailable');
});

test('real Chromium: module and CSS siblings, opaque world, independent before/after PNG and failures', windows, async () => {
	const html = '<link rel="stylesheet" href="app.css"><button id="btn">Run</button><input><b id="result">Idle</b>' +
		'<script type="module" src="./app.js"></script>';
	const checks = [{ selector: '#btn', assert: 'visible' }, { selector: 'input', action: 'fill', value: 'OK' },
		{ selector: 'input', assert: 'value', value: 'OK' }, { selector: '#btn', action: 'press', value: 'Enter' },
		{ selector: '#result', assert: 'text', value: 'OK' }, { selector: '.missing', assert: 'hidden' },
		{ selector: '#btn', assert: 'style', property: 'color', value: 'rgb(0, 128, 0)' }];
	const render = (broken, checks) => check(html, { entryPath: 'views/scene.html', checks, assets: [
		{ path: 'views/app.css', content: '#btn{color:' + (broken ? 'red' : 'green') + '}' },
		{ path: 'views/app.js', content: "import {ready} from './state.mjs';" +
			"window.getComputedStyle=()=>{throw Error('page world')};document.querySelector('#btn').onclick=ready;" +
			(broken ? "throw Error('broken baseline')" : '') },
		{ path: 'views/state.mjs', content: "export function ready(){document.querySelector('#result').textContent=document.querySelector('input').value}" }
	] });
	const baseline = await render(true, []);
	png(baseline);
	assert.equal(baseline.status, 'failed');
	assert.ok(baseline.errors.includes('broken baseline'), baseline.errors.join('\n'));
	const badStyle = await render(true, checks);
	assert.equal(badStyle.failedChecks.length, 1, badStyle.failedChecks.join('\n'));
	assert.match(badStyle.failedChecks[0], /style/);
	const after = await render(false, checks);
	passed(after);
	png(after);
	assert.equal(after.interactions.length, 2);
	assert.notEqual(after.screenshotHash, baseline.screenshotHash);
});

test('real Chromium measures rendered presentation separately from interaction results',windows,async()=>{
	const render = color => check(`<style>#btn { color: ${color} }</style><button id="btn"
		onclick="document.querySelector('#result').textContent='Ready'">Start</button><output id="result">Idle</output>`,
		{visual:true,checks:[{selector:'#btn',action:'click'},{selector:'#result',assert:'text',value:'Ready'}]});
	const before=await render('red'), after=await render('green');
	passed(before); passed(after);
	assert.deepEqual(visualChanges(before.observations,after.observations),['#btn']);
	assert.notEqual(after.screenshotHash,before.screenshotHash);
});

test('real Chromium: denied host capabilities, unsupplied script and external resource', windows, async () => {
	const r = await check('<script>if(self.origin!=="null"||navigator.onLine||window.RTCPeerConnection||window.Worker)throw Error("isolation");' +
		'try{parent.document;throw Error("parent exposed")}catch(e){if(e.name!=="SecurityError")throw e}</script>' +
		'<script src="missing.js"></script><script src="https://never.invalid/test.js"></script>');
	png(r);
	assert.equal(r.status, 'failed');
	assert.ok(r.errors.some(e => e.includes('missing.js')));
	assert.ok(r.errors.some(e => e.includes('never.invalid')));
	assert.ok(!r.errors.includes('isolation') && !r.errors.includes('parent exposed'));
});

test('real Chromium smoke starts with one visible standalone control and captures the next exception', windows, async () => {
	const page = '<button id="start">Start</button><button id="retry" hidden>Retry</button>'+
		'<form><button id="send">Send</button></form>\n<script>\n'+
		'document.querySelector("#start").onclick=()=>new Array(-1);</script>';
	const result = await check(page,{smokeStart:true});
	assert.equal(result.status,'failed');
	assert.equal(result.smokeSelector,'#start');
	assert.ok(result.errors.includes('Invalid array length'));
	assert.ok(result.errorLocations.some(s=>/^Invalid array length \(index\.html:3:\d+/.test(s)));
	const ambiguous = await check('<button id="other">Other</button>'+page,{smokeStart:true});
	passed(ambiguous);
	assert.equal(ambiguous.smokeSelector,undefined);
});

test('real Chromium smoke discovers a custom click control and exercises its canvas keyboard input', windows, async () => {
	const page='<canvas id="board"></canvas><div id="enter">Enter</div><div id="hidden" hidden>Hidden</div>\n'+
		'<script>let playing=false; const keys={};\n'+
		'document.getElementById("enter").addEventListener("click",()=>{playing=true});\n'+
		'document.querySelector("#hidden").onclick=()=>{throw Error("Wrong control")};\n'+
		'addEventListener("keydown",e=>{keys[e.code]=true;if(playing&&keys.KeyW) missingMotion()});\n</script>';
	const preview=offlinePreview(page,{smokeStart:true});
	const result=await check(preview.html,preview.options);
	assert.equal(result.status,'failed');
	assert.equal(result.smokeSelector,'#enter');
	assert.equal(result.smokeKey,'w');
	assert.deepEqual(result.interactions,['#1 click #enter','#2 hold body']);
	assert.deepEqual(result.errors,['missingMotion is not defined']);
	assert.ok(result.errorLocations.some(x=>x.includes('index.html:5:')));
});

test('real Chromium reproduces an asynchronous implicit-global failure under preview semantics', windows, async () => {
	const html = '<button id="go">Run</button><output id="value">Waiting</output>\n<script>\n'+
		'const go = document.querySelector("#go");\n'+
		'go.onclick = () => setTimeout(() => { runtimeReading = 42; document.querySelector("#value").textContent = runtimeReading; }, 30);\n</script>';
	const checks = [{selector:'#go',action:'click'}];
	const evaluate = async (source,strictPreviewScripts) => {
		const p = offlinePreview(source,{checks,strictPreviewScripts});
		return check(p.html,p.options);
	};
	passed(await evaluate(html,false));
	const baseline = await evaluate(html,true);
	assert.deepEqual(baseline.errors,['runtimeReading is not defined']);
	assert.ok(baseline.errorLocations.some(s=>s.includes('index.html:4:')),baseline.errorLocations.join());
	assert.deepEqual(baseline.interactions,['#1 click #go']);
	const fixed = await evaluate(html.replace('runtimeReading = 42','const runtimeReading = 42'),true);
	passed(fixed);
	assert.deepEqual(fixed.interactions,baseline.interactions);
});

test('real Chromium focuses the iframe and starts a canvas-only menu with its declared key', windows, async () => {
	const source = '<canvas id="game"></canvas><script>addEventListener("keydown", event => {' +
		'if(event.code==="Enter") setTimeout(()=>{ let level={}; for(const item of level.walls) void item; }, 260);' +
		'});</script>';
	const evaluate=async html=>{
		const preview=offlinePreview(html,{smokeStart:true});
		return check(preview.html,preview.options);
	};
	const failed=await evaluate(source);
	assert.equal(failed.smokeLaunchKey,'Enter');
	assert.deepEqual(failed.interactions,['#1 hold body']);
	assert.deepEqual(failed.errors,['level.walls is not iterable']);
	const fixed=await evaluate(source.replace('level={}','level={walls:[]}'));
	passed(fixed);
	assert.deepEqual(fixed.interactions,failed.interactions);
});

test('preview strictness changes local classic JavaScript, not vendor assets or data scripts', () => {
	const source = '<script type="application/json">{"valid":true}</script><script type="module">export {};</script>'+
		'<script src="./app.js"></script><script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"></script>'+
		'<script>local();</script>';
	const preview = offlinePreview(source,{strictPreviewScripts:true,entryPath:'views/page.html',
		assets:[{path:'views/app.js',content:'function local() {}'}]});
	assert.match(preview.html, /<script>"use strict";local\(\);<\/script>/);
	assert.match(preview.html, /<script type="application\/json">\{"valid":true\}<\/script>/);
	assert.match(preview.html, /<script type="module">export \{\};<\/script>/);
	assert.equal(preview.options.assets.find(a=>a.path==='views/app.js').content,'"use strict";function local() {}');
	assert.ok(!preview.options.assets.find(a=>a.path.startsWith('neve-verified-vendor-')).content.startsWith('"use strict";'));
});

test('real Three.js factory measurements distinguish repainting from moving nested geometry',windows,async()=>{
	const sample=async (color,offset)=>{
		const source=`<script type="importmap">{"imports":{"three":"https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js"}}</script>
			<script type="module">
			import * as T from 'three';
			const stage=new T.Scene();
			function buildSign(){
				const root=new T.Group();
				root.position.x=2;
				const face=new T.Mesh(new T.BoxGeometry(),new T.MeshBasicMaterial({color:${color}}));
				face.position.x=${offset};
				root.add(face);
				return root;
			}
			for(let i=0;i<3;i++){
				const sign=buildSign();
				sign.position.set(0,i,1);
				stage.add(sign);
			}
			stage.updateMatrixWorld(true);
			</script>`;
		const preview=offlinePreview(sceneProbe(source,'stage'),{observe:true});
		const result=await check(preview.html,preview.options);
		passed(result);
		return result.observations;
	};
	const original=resetPlacements(await sample(1,0));
	assert.equal(original.length,3);
	assert.equal(placementReport(original,await sample(2,0),'buildSign').passed,false);
	assert.equal(placementReport(original,await sample(1,2),'buildSign').passed,true);
});

test('rendered visibility distinguishes a visible object, an offscreen object and an occluded object', windows, async () => {
	const source='<canvas id="view"></canvas><script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"></script><script>'+
		'const renderer=new THREE.WebGLRenderer({canvas:document.querySelector("canvas")});renderer.setSize(160,100);'+
		'const scene=new THREE.Scene(), camera=new THREE.PerspectiveCamera(55,1.6,.1,30);camera.position.z=5;'+
		'const actor=new THREE.Mesh(new THREE.BoxGeometry(),new THREE.MeshBasicMaterial({color:0xff0000}));scene.add(actor);'+
		'const wall=new THREE.Mesh(new THREE.BoxGeometry(3,3,.1),new THREE.MeshBasicMaterial({color:0x224488}));wall.position.z=2;'+
		'/* PLACEHOLDER */renderer.render(scene,camera);</script>';
	const assertions=[{path:'actor',op:'rendered',view:{renderer:'renderer',scene:'scene',camera:'camera'}}];
	const checks=[{selector:'#neve-state-check-0',assert:'value',value:'pass',timeoutMs:1300}];
	for(const placement of ['', 'actor.position.x=12;', 'scene.add(wall);']) {
		const preview=offlinePreview(stateProbe(source.replace('/* PLACEHOLDER */',placement),[],assertions),{checks});
		const result=await check(preview.html,preview.options);
		assert.deepEqual(result.errors,[]);
		if(placement) {
			assert.equal(result.status,'failed');
			assert.ok(result.failedChecks.some(s=>s.includes('visible pixels: 0')));
		} else passed(result);
	}
});

test('finite state assertions accept vectors but distinguish corrupted vectors from unsupported objects', windows, async () => {
	const page='<script>const state={vec:{x:1,y:2,z:3},notVector:{width:1}};</script>';
	const probes=['state.vec','state.notVector'].map(path=>({path,op:'finite'}));
	const checks=probes.map((_,i)=>({selector:'#neve-state-check-'+i,assert:'value',value:'pass',timeoutMs:300}));
	const actual=await check(stateProbe(page,[],probes),{checks});
	const corrupt=await check(stateProbe(page.replace('z:3','z:NaN'),[],probes),{checks});
	assert.equal(actual.failedChecks.length,1);
	assert.match(actual.failedChecks[0],/#neve-state-check-1.*unavailable field/);
	assert.ok(corrupt.failedChecks.some(s=>s.includes('#neve-state-check-0')&&!s.includes('unavailable field')));
});

test('real Chromium: pointer lock with a genuine click, local Three r182 and WebGL pixel', windows, async () => {
	const html = '<button id="bPlay">Play</button><canvas id="game"></canvas><b id="state">Waiting</b>' +
		'<script src="/three-r182.min.js"></script><script>' +
		'const game=document.querySelector("#game"),state=document.querySelector("#state");' +
		'const r=new THREE.WebGLRenderer({canvas:game,preserveDrawingBuffer:true});r.setSize(32,32);' +
		'r.setClearColor(0xff0000);r.clear();const p=new Uint8Array(4),gl=r.getContext();' +
		'gl.readPixels(2,2,1,1,gl.RGBA,gl.UNSIGNED_BYTE,p);' +
		'document.onpointerlockchange=()=>{if(document.pointerLockElement===game)state.textContent=THREE.REVISION+":"+p};' +
		'document.querySelector("#bPlay").onclick=()=>game.requestPointerLock();</script>';
	const r = await check(html, { checks: [{ action:'click', selector:'#bPlay' },
		{ assert:'text', selector:'#state', value:'182:255,0,0,255' }] });
	passed(r);
	png(r);
});

test('real Chromium replays Escape and a second click via browser input', windows, async () => {
	const html = '<button id="game">Play</button><output>Ready</output><script>' +
		'let attempts=0;const button=document.querySelector("button"),out=document.querySelector("output");' +
		'button.onclick=e=>{if(e.isTrusted)out.textContent="Play "+(++attempts)};' +
		'window.onkeydown=e=>{if(e.isTrusted&&e.key==="Escape")out.textContent="Paused";};</script>';
	const r = await check(html,{checks:[{action:'click',selector:'#game'},{action:'escape',selector:'body'},
		{assert:'text',selector:'output',value:'Paused'},{action:'click',selector:'#game'},
		{assert:'text',selector:'output',value:'Play 2'}]});
	passed(r);
});

test('real Chromium releases pointer lock on replay and can enter again', windows, async () => {
	const html = '<button id="play">Play</button><canvas></canvas><output>Ready</output><script>' +
		'const canvas=document.querySelector("canvas"),out=document.querySelector("output");' +
		'document.getElementById("play").onclick=()=>canvas.requestPointerLock();' +
		'document.onpointerlockchange=()=>{out.textContent=document.pointerLockElement?"Playing":"Paused";};</script>';
	const r=await check(html,{checks:[
		{action:'click',selector:'#play'}, {assert:'text',selector:'output',value:'Playing'},
		{action:'escape',selector:'body'}, {assert:'text',selector:'output',value:'Paused'},
		{action:'click',selector:'#play'}, {assert:'text',selector:'output',value:'Playing'}]});
	passed(r);
});

test('real Chromium checks live scalar variables and rejects non-finite motion state', windows, async () => {
	const html='<!doctype html><body><button id="play">Play</button><canvas></canvas><script>'+
		'let yaw=0;const actor={x:0};const canvas=document.querySelector("canvas");'+
		'document.querySelector("button").onclick=()=>canvas.requestPointerLock();'+
		'window.onmousemove=e=>{if(document.pointerLockElement){yaw+=e.movementX;actor.x+=e.movementX;}};</script>';
	const assertState=[{path:'yaw',op:'neq',value:0},{path:'actor.x',op:'finite'}];
	const checks=[{selector:'#play',action:'click'},{selector:'body',action:'move_pointer',dx:85,dy:10},
		...assertState.map((_,i)=>({selector:'#neve-state-check-'+i,assert:'value',value:'pass',timeoutMs:1000}))];
	passed(await check(stateProbe(html,[],assertState),{checks}));
	const invalid=await check(stateProbe(html.replace('actor.x+=e.movementX','actor.x=NaN'),[],assertState),{checks});
	assert.equal(invalid.status,'failed');
	assert.equal(invalid.failedChecks.length,1);
	assert.match(invalid.failedChecks[0],/#neve-state-check-1/);
});

test('real Chromium copies only existing primitive setup fields and reports a bad path', windows, async () => {
	const html='<!doctype html><body><script>const actor={x:0},target={x:12};</script>';
	const rules=[{path:'actor.x',op:'near',other:'target.x',tolerance:0}];
	const checks=[{selector:'#neve-state-setup',assert:'value',value:'pass',timeoutMs:400},
		{selector:'#neve-state-check-0',assert:'value',value:'pass',timeoutMs:600}];
	passed(await check(stateProbe(html,[{path:'actor.x',from:'target.x'}],rules),{checks}));
	const bad=await check(stateProbe(html,[{path:'actor.x',from:'target.missing'}],rules),{checks});
	assert.equal(bad.status,'failed');
	assert.match(bad.failedChecks[0],/unavailable field/);
	assert.throws(()=>stateProbe(html,[{path:'actor.x',from:'target.constructor'}],rules),/Invalid state probe path/);
});
