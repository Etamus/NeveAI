import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import test from 'node:test';
import { runBrowserCheck as check } from '../browser-check.mjs';

const windows = { skip: process.platform !== 'win32' || process.arch !== 'x64' };
const png = r => {
	assert.ok(r.screenshot, r.reason);
	const bytes = Buffer.from(r.screenshot.base64, 'base64');
	assert.equal(bytes.readUInt32BE(16), 960);
	assert.equal(bytes.readUInt32BE(20), 640);
	assert.equal(r.screenshotHash, createHash('sha256').update(bytes).digest('hex'));
};
const passed = r => assert.equal(r.status, 'passed', [r.reason, ...r.errors, ...r.failedChecks].join('\n'));

test('rejects unsafe or oversized input without producing browser evidence', async () => {
	for (const c of [{ action: 'evaluate', selector: 'body' }, { assert: 'style', property: 'background-image', value: 'none', selector: 'p' },
		{action:'click',selector:'p',timeoutMs:4001},
		{ action: 'click', selector: 'body >> nth=0' }, { action: 'press', selector: 'p', value: 'Alt+F4' }]) {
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
