import { access, mkdir, mkdtemp, readFile, readdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';
import { chromium, selectors } from 'playwright-core';

const origin = 'https://artifact.invalid';
const shell = 'https://checker.invalid/shell';
const viewport = { width: 960, height: 640 };
const policy = "sandbox allow-scripts allow-pointer-lock; default-src 'none'; script-src " + origin + " 'unsafe-inline'; " +
	"style-src " + origin + " 'unsafe-inline'; img-src data: blob:; font-src data:; media-src data: blob:; " +
	"connect-src 'none'; frame-src 'none'; worker-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'";
const headers = {
	'Connection-Allowlist': '("https://artifact.invalid/*");webrtc=block;redirects=block',
	'Referrer-Policy': 'no-referrer', 'X-DNS-Prefetch-Control': 'off',
	'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), usb=(), serial=(), hid=(), display-capture=(), clipboard-read=(), clipboard-write=(), payment=()'
};

async function candidates() {
	const drive = path.parse(process.env.SystemRoot).root;
	const result = [];
	for (const dir of ['Program Files (x86)', 'Program Files']) {
		const ms = path.join(drive, dir, 'Microsoft');
		result.push(path.join(ms, 'Edge/Application/msedge.exe'));
		for (const [sub, name] of [['EdgeCore', 'msedge.exe'], ['EdgeWebView/Application', 'msedgewebview2.exe']]) {
			const root = path.join(ms, sub);
			const versions = (await readdir(root).catch(() => [])).filter(x => /^\d+(\.\d+){3}$/.test(x))
				.sort((a,b) => b.localeCompare(a, 'en', { numeric: true }));
			for (const v of versions) result.push(path.join(root, v, name));
		}
	}
	const store = fileURLToPath(new URL('../../.desktop/', import.meta.url));
	try {
		const { runtime } = JSON.parse(await readFile(path.join(store, 'installed.json'), 'utf8'));
		if (/^runtime-\d+(\.\d+){3}-x64-[0-9a-f]{8}$/.test(runtime))
			result.push(path.join(store, runtime, 'msedgewebview2.exe'));
	} catch { /* Optional fixed WebView2 runtime was not provisioned. */ }
	return result;
}

let registration;
async function launch(signal, profile) {
	registration ??= Promise.all([selectors.register('nevecss', () => ({
		query: (root, selector) => root.querySelector(selector),
		queryAll: (root, selector) => Array.from(root.querySelectorAll(selector))
	}), { contentScript: true }), selectors.register('nevestyle', () => {
		const matches = (root, encoded) => {
			const [selector, property, value] = JSON.parse(decodeURIComponent(encoded));
			const nodes = root.querySelectorAll(selector);
			return nodes.length === 1 && getComputedStyle(nodes[0]).getPropertyValue(property) === value ? [nodes[0]] : [];
		};
		return { queryAll: matches, query: (root, encoded) => matches(root, encoded)[0] };
	}, { contentScript: true })]);
	await registration;
	let reason = 'No supported local Microsoft Chromium executable';
	for (const executablePath of await candidates()) {
		signal.throwIfAborted();
		if (!await access(executablePath).then(() => true, () => false)) continue;
		let browser;
		try {
			browser = await chromium.launch({ executablePath, chromiumSandbox: true, headless: true, timeout: 5000,
				env: { SystemRoot: process.env.SystemRoot, WINDIR: process.env.SystemRoot,
					SystemDrive: path.parse(process.env.SystemRoot).root.slice(0, 2),
					PATH: path.join(process.env.SystemRoot, 'System32'),
					TEMP: profile, TMP: profile, USERPROFILE: profile, HOME: profile,
					APPDATA: path.join(profile, 'AppData/Roaming'), LOCALAPPDATA: path.join(profile, 'AppData/Local') },
				ignoreDefaultArgs: ['--disable-popup-blocking', '--disable-ipc-flooding-protection', '--disable-hang-monitor'],
				args: ['--lang=en-US', '--disable-extensions', '--disable-background-networking', '--disable-sync',
					'--disable-component-update', '--disable-default-apps', '--no-pings', '--mute-audio',
					'--proxy-server=http://discard.invalid:9', '--proxy-bypass-list=<-loopback>',
					'--host-resolver-rules=MAP * ~NOTFOUND', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
					'--enable-unsafe-swiftshader', '--use-angle=swiftshader'] });
			if (Number(browser.version().split('.')[0]) < 152) throw Error('Chromium 152+ required for Connection-Allowlist');
			const p = await browser.newPage();
			await p.goto('edge://sandbox', { timeout: 2500 });
			const renderer = p.getByText('Sandbox Status', { exact: true });
			await renderer.first().waitFor({ timeout: 2000 });
			await p.waitForFunction(() => /Renderer\s+Renderer\s+Lockdown\s+S-1-16-0/.test(document.body.innerText),
				undefined, { timeout: 2000 });
			await p.close();
			return browser;
		} catch (e) {
			await browser?.close().catch(() => {});
			reason = 'Local Chromium sandbox unavailable: ' + e.message.split('\n')[0];
		}
	}
	throw Error(reason);
}

async function interact(frame, c) {
	const el = frame.locator('nevecss=' + c.selector), timeout = c.timeoutMs ?? (c.action ? 2400 : 800);
	if (c.action === 'click') return el.click({ timeout });
	if (c.action === 'press') return el.press(c.value, { timeout });
	if (c.action === 'fill') return el.fill(c.value, { timeout });
	await el.count();
	if (['hidden', 'visible'].includes(c.assert)) return el.waitFor({ state: c.assert, timeout });
	if (c.assert === 'style') {
		const encoded = encodeURIComponent(JSON.stringify([c.selector, c.property, c.value]));
		return frame.locator('nevestyle=' + encoded).waitFor({ state: 'attached', timeout });
	}
	const end = Date.now() + timeout;
	let actual;
	do {
		actual = c.assert === 'text' ? (await el.innerText({ timeout })).trim() : await el.inputValue({ timeout });
		if (actual === c.value) return;
		await delay(50);
	} while (Date.now() < end);
	throw Error('Assertion did not match: expected '+JSON.stringify(c.value.slice(0,100))+', observed '+JSON.stringify(actual.slice(0,100)));
}

export async function inspect({ html, checks, assets, entryPath }, signal) {
	const profile = await mkdtemp(path.join(tmpdir(), 'neve-check-'));
	let browser;
	const stop = () => { void browser?.close().catch(() => {}); };
	signal.addEventListener('abort', stop, { once: true });
	try {
		// Windows Known Folder resolution needs these even with an explicit --user-data-dir.
		// The production worker deliberately has no usable Windows user profile.
		await mkdir(path.join(profile, 'AppData/Roaming'), { recursive: true });
		await mkdir(path.join(profile, 'AppData/Local'), { recursive: true });
		browser = await launch(signal, profile);
		signal.throwIfAborted();
		const context = await browser.newContext({ viewport, offline: true, permissions: [],
			acceptDownloads: false, deviceScaleFactor: 1, locale: 'en-US', timezoneId: 'UTC' });
		await context.addInitScript(() => {
			for (const k of ['RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCIceGatherer', 'WebTransport',
				'showOpenFilePicker', 'showSaveFilePicker', 'showDirectoryPicker', 'Worker', 'SharedWorker']) {
				Object.defineProperty(window, k, { value: undefined, configurable: false, writable: false });
			}
		});
		const page = await context.newPage();
		const errors = [], failedChecks = [], interactions = [];
		const report = msg => {
			const s = String(msg).slice(0, 512);
			if (errors.length < 32 && !errors.includes(s)) errors.push(s);
		};
		page.on('pageerror', e => report(e.message));
		page.on('console', m => { if (m.type() === 'error') report(m.text()); });
		page.on('dialog', d => { void d.dismiss().catch(() => {}); });
		page.on('filechooser', () => report('File picker blocked'));
		page.on('download', d => { report('Download blocked'); void d.cancel().catch(() => {}); });
		context.on('page', p => { report('Popup blocked'); void p.close().catch(() => {}); });
		page.on('requestfailed', r => report('Request failed: ' + r.url().slice(0, 300)));
		await context.routeWebSocket('**/*', ws => { report('WebSocket blocked'); ws.close(); });
		const docs = new Map(assets.map(a => [origin + '/' + a.path, a.content]));
		const entry = origin + '/' + entryPath;
		let stage = 0;
		await context.route('**/*', async route => {
			const req = route.request(), url = new URL(req.url());
			url.search = url.hash = '';
			const doc = (body, csp) => route.fulfill({ contentType: 'text/html; charset=utf-8', body,
				headers: { ...headers, 'Content-Security-Policy': csp } });
			if (req.method() === 'GET') {
				if (stage === 0 && req.isNavigationRequest() && url.href === shell) {
					stage++;
					return doc('<style>*{margin:0}iframe{border:0;width:100vw;height:100vh;display:block}</style>' +
						'<iframe sandbox="allow-scripts allow-pointer-lock" src="' + origin + '/.probe"></iframe>',
						"default-src 'none'; frame-src " + origin + "; style-src 'unsafe-inline'; base-uri 'none'");
				}
				if (stage === 1 && req.isNavigationRequest() && url.href === origin + '/.probe') {
					stage++;
					return doc('<!doctype html><title>Probe</title>', policy);
				}
				if (stage === 2 && req.isNavigationRequest() && url.href === entry && req.frame().parentFrame() === page.mainFrame()) {
					stage++;
					return doc(html, policy);
				}
				if (stage === 3 && !req.isNavigationRequest() && ['stylesheet', 'script'].includes(req.resourceType())) {
					let body = docs.get(url.href);
					if (url.href === origin + '/three-r182.min.js')
						body = await readFile(new URL('../neveai/export_assets/three-r182.min.js', import.meta.url), 'utf8').catch(() => undefined);
					if (body !== undefined) return route.fulfill({ body,
						contentType: url.pathname.endsWith('.css') ? 'text/css' : 'text/javascript',
						headers: { 'Access-Control-Allow-Origin': '*', 'X-Content-Type-Options': 'nosniff' } });
				}
			}
			report('Blocked resource: ' + url.href.slice(0, 300));
			return route.abort('blockedbyclient');
		});
		await page.goto(shell, { waitUntil: 'load', timeout: 3500 });
		const frame = page.frames().find(f => f.url() === origin + '/.probe');
		if (!frame || !await frame.evaluate(() => {
			try { void parent.document; return false; } catch { /* opaque frame */ }
			try { if (navigator.serviceWorker) return false; } catch { /* sandbox denies service workers */ }
			return self.origin === 'null' && !window.RTCPeerConnection && !window.WebTransport && !navigator.onLine;
		})) throw Error('Opaque offline frame isolation unavailable');
		await frame.goto(entry, { waitUntil: 'load', timeout: 5000 });
		if (stage !== 3) throw Error('Artifact document not loaded');
		await delay(200);
		for (const [i, c] of checks.entries()) {
			signal.throwIfAborted();
			const label = '#' + (i + 1) + ' ' + (c.action ?? c.assert) + ' ' + c.selector;
			try {
				await interact(frame, c);
				if (c.action) interactions.push(label);
			} catch (e) {
				let detail='';
				if(c.action==='click'){
					try{
						const facts=await frame.evaluate(selector=>{
							const el=document.querySelector(selector),r=el?.getBoundingClientRect();
							const describe=n=>n?n.tagName+(n.id?'#'+n.id.slice(0,64):''):'none';
							return {target:describe(el),display:el?getComputedStyle(el).display:null,
								hit:r?describe(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)):null,
								pointerLock:describe(document.pointerLockElement)};
						},c.selector);
						detail=' '+JSON.stringify(facts).slice(0,240);
					}catch{ /* Preserve the original action failure. */ }
				}
				failedChecks.push((label + ': ' + e.message.split('\n')[0]+detail).slice(0,512));
				if(c.action) break; // Later steps cannot assume this interaction happened.
			}
		}
		await delay(200);
		const png = await page.screenshot({ type: 'png', timeout: 3000 });
		if (frame.url().split('#')[0] !== entry) report('Unexpected artifact navigation');
		return { errors, failedChecks, interactions, png: png.toString('base64') };
	} finally {
		signal.removeEventListener('abort', stop);
		try { await browser?.close(); } finally {
			await rm(profile, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 });
		}
	}
}
