// Explicit opt-in: this sends two real requests and creates two synthetic artifacts.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { mkdtemp, writeFile, readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { runBrowserCheck } from '../backend/project_agent/browser-check.mjs';
import { offlinePreview } from '../backend/project_agent/offline-preview.mjs';

const root = fileURLToPath(new URL('../', import.meta.url));
const base = 'http://127.0.0.1:8080';
const fixture = `<!doctype html><html lang="pt-BR"><title>Contador de teste</title>
<output id="valor">0</output><button id="mais">Somar</button>
<script>let valor = 0;
function somar(){ document.querySelector('#valor').textContent = String(++valor); }
document.querySelector('#mais').onclick = somar;</script></html>`;
const broken = fixture.replace('.onclick = somar;', '.onclick = somarr;');

function preflight() {
	return JSON.parse(execFileSync(root + '/backend/neveai/venv/Scripts/python.exe',
		['-B', 'scripts/prepare_live_worker.py'], {cwd: root, encoding: 'utf8'}));
}

function counter(step) {
	const value = n => ({selector:'#valor', assert:'text', value:String(n)});
	const click = {selector:'#mais',action:'click'};
	return [value(0),click,value(step),click,value(2*step)];
}

async function preview(dir, label, html, checks) {
	const offline = offlinePreview(html, {checks});
	const r = await runBrowserCheck(offline.html, offline.options);
	if (r.screenshot) await writeFile(join(dir, label+'.png'), Buffer.from(r.screenshot.base64, 'base64'));
	console.log(label, JSON.stringify({status:r.status, reason:r.reason, errors:r.errors,
		failedChecks:r.failedChecks, interactions:r.interactions.length, png:!!r.screenshot}));
	assert.ok(r.screenshot, 'Browser did not produce screenshot');
	return r;
}

async function revise(model, target) {
	const started = Date.now();
	const r = await fetch(base + '/api/chat/completions', {
		method: 'POST', redirect: 'error', headers: {'Content-Type': 'application/json'},
		body: JSON.stringify({model, stream: false, features: {artifact_edit: true},
			artifact_edit: {name: 'contador-validacao.html', language: 'html', ...target},
			messages: [{role: 'user', content: target.instruction ?? target.diagnostic}]})
	});
	if (!r.ok) {
		const detail = (await r.json().catch(()=>({}))).detail;
		throw new Error('Worker HTTP '+r.status+': '+(typeof detail==='string'?detail.slice(0,240):'request failed'));
	}
	const data = await r.json();
	assert.equal(data.model, model);
	assert.equal(data.choices?.[0]?.finish_reason, 'stop');
	const path = data.choices[0].message.content.match(/\((\/api\/v1\/files\/[0-9a-f-]{36}\/content)\)/i)?.[1];
	assert.ok(path, 'No new revision link');
	const file = await fetch(base + path, {redirect: 'error'});
	assert.equal(file.status, 200);
	const html = await file.text();
	assert.ok(html !== target.source, 'Worker returned unchanged source');
	return {html, path, seconds: (Date.now() - started) / 1000};
}

async function main() {
	const [approval,only,...extra] = process.argv.slice(2);
	assert.ok(approval === '--run-live' && !extra.length && (!only || ['game','edit','repair'].includes(only)), 'Live run requires explicit opt-in');
	const state = preflight();
	const model = 'local/' + state.profile.filename.replace(/\.gguf$/i, '');
	const dir = await mkdtemp(join(root,'logs','qwen-worker-live-'));
	console.log('Evidence:',dir);
	const game = JSON.parse(await readFile(join(root,'logs/tomb-replay-dec07/new-click-packet.json'),'utf8'));
	const play = [{selector:'#bPlay',action:'click'},{selector:'#menu',assert:'hidden'},{selector:'#c',assert:'visible'}];
	const cases = [
		{label:'edit',source:fixture,before:counter(1),after:counter(2),target:{mode:'edit',
			instruction:'Altere o incremento para dois por clique. Preserve os IDs valor e mais e o valor inicial zero.'}},
		{label:'repair',source:broken,before:counter(0),after:counter(1),error:/somarr/,target:{}},
		{label:'game',source:game.target.source,before:play,after:play,error:/cumbs/,target:{
			diagnostic:game.prompt,stack_symbols:game.target.stack_symbols}}
	];
	for (const x of cases) {
		if (only && only !== x.label) continue;
		try {
			assert.deepEqual(preflight(),state);
			const b=await preview(dir,x.label+'-before',x.source,x.before);
			if (x.error) {
				const d=b.errors.find(e=>x.error.test(e));
				assert.ok(d,'Baseline did not reproduce reported error');
				x.target.diagnostic ??= d;
			} else assert.equal(b.status,'passed');
			assert.deepEqual(preflight(),state);
			const r=await revise(model,{source:x.source,...x.target});
			const a=await preview(dir,x.label+'-after',r.html,x.after);
			assert.equal(a.status,'passed');
			console.log(x.label,'PASS',r.seconds,'s');
		} catch(e) {
			console.log(x.label,'FAIL',String(e.message).split('\n')[0].slice(0,260));
			process.exitCode=1;
		}
	}
	assert.deepEqual(preflight(),state);
}

main().catch(error => {
	console.error('Validation stopped:', String(error.message).split('\n')[0].slice(0, 160));
	process.exitCode = 1;
});
