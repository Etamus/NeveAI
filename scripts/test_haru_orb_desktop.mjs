import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { chromium } from '../logs/ui-image-26/node_modules/playwright/index.mjs';

const [host, runtime] = process.argv.slice(2);
assert(host && runtime, 'Pass the installed NeveAI.Window.exe and WebView2 runtime directory');
const server = createServer().listen(0, '127.0.0.1');
await once(server, 'listening');
const port = server.address().port;
await new Promise(resolve => server.close(resolve));
const dir = await mkdtemp(join(tmpdir(), 'neve-orb-test-'));
const child = spawn(host, ['--root', resolve('.'), '--runtime', runtime, '--profile', join(dir, 'profile')], {
	windowsHide: true, env: { ...process.env, NEVE_WEBVIEW2_DEBUG_PORT: String(port) }
});
const exited = once(child, 'exit');
try {
	const base = 'http://127.0.0.1:' + port;
	let endpoint;
	for (let i = 0; i < 80 && !endpoint; i++) {
		await delay(250);
		endpoint = await fetch(base + '/json/version').then(r => r.json()).then(r => r.webSocketDebuggerUrl).catch(() => null);
	}
	assert(endpoint, 'Isolated desktop test window failed to start');
	const browser = await chromium.connectOverCDP(endpoint);
	const page = browser.contexts()[0].pages()[0];
	await page.getByRole('button', {name:/^(Voice mode|Modo de voz)$/i}).waitFor();
	await page.emulateMedia({reducedMotion:'reduce'});
	await page.evaluate(() => {
		navigator.mediaDevices.getUserMedia = async () => {
			const audio = new AudioContext();
			const destination = audio.createMediaStreamDestination();
			const osc = audio.createOscillator();
			const gain = audio.createGain();
			const lfo = audio.createOscillator();
			const depth = audio.createGain();
			gain.gain.value = .05; depth.gain.value = .049; lfo.frequency.value = 2.3;
			lfo.connect(depth); depth.connect(gain.gain);
			osc.connect(gain); gain.connect(destination); osc.start(); lfo.start();
			return destination.stream;
		};
	});
	await page.route('**/api/v1/audio/voice/profile', route => route.fulfill({json:{custom:false}}));
	await page.routeWebSocket('**/api/v1/audio/voice', ws => {
		let rate;
		ws.onMessage(data => {
			if (typeof data === 'string') {
				rate = JSON.parse(data).sample_rate;
				ws.send(JSON.stringify({type:'started',sample_rate:24000}));
			} else ws.send(Buffer.alloc(2*Math.floor(data.length/2*24000/rate)));
		});
	});
	await page.getByRole('button', {name:/^(Voice mode|Modo de voz)$/i}).click();
	await page.getByText(/^(Go ahead|Pode falar)$/).waitFor();
	const orb = page.locator('[data-haru-waveform]');
	await orb.locator('img').evaluate(img => img.decode());
	const samples = [];
	for (let i = 0; i < 4; i++) {
		await delay(300);
		const png = (await orb.screenshot()).toString('base64');
		samples.push(await page.evaluate(async png => {
			const img = new Image(); img.src = 'data:image/png;base64,' + png; await img.decode();
			const ctx = document.createElement('canvas').getContext('2d'); ctx.drawImage(img,0,0,32,32);
			return Array.from(ctx.getImageData(8,8,16,16).data).filter((_,i) => i%4===0);
		}, png));
	}
	for (const [i, frame] of samples.slice(1).entries()) {
		const changed = frame.filter((v,j) => Math.abs(v-samples[i][j])>5).length/frame.length;
		assert(changed>.15, 'Fog interior frozen in WebView2');
		console.log('WebView2, silent output, reduced motion: changed interior pixels', Math.round(changed*100)+'%');
	}
	await page.locator('.call').screenshot({path:'logs/haru-modal-desktop.png'});
	if (process.env.NEVE_TEST_FFMPEG) {
		const encoder = spawn(process.env.NEVE_TEST_FFMPEG, ['-hide_banner','-loglevel','error','-y',
			'-f','image2pipe','-framerate','12','-vcodec','png','-i','pipe:0',
			'-vf','split[a][b];[a]palettegen[p];[b][p]paletteuse','-loop','0','logs/haru-modal-desktop.gif'],
			{windowsHide:true, stdio:['pipe','ignore','inherit']});
		const done = once(encoder,'exit');
		try {
			for(let i=0; i<48; i++) {
				const start = Date.now();
				encoder.stdin.write(await page.locator('.call').screenshot());
				await delay(Math.max(0,83-(Date.now()-start)));
			}
		} finally { encoder.stdin.end(); }
		assert.equal((await done)[0], 0);
	}
	await page.getByRole('button',{name:/^(End|Encerrar)$/i}).click();
} finally {
	child.kill(); await exited;
	assert.equal(dirname(dir), tmpdir());
	await rm(dir,{force:true,recursive:true,maxRetries:12,retryDelay:250});
}
