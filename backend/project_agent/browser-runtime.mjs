import { access, mkdir, mkdtemp, readFile, readdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';
import { chromium, selectors } from 'playwright-core';
import { readBrowserModule } from './browser-vendors.mjs';
import { failureTimeline } from './browser-trace.mjs';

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

async function interact(frame, c, page) {
	const el = frame.locator('nevecss=' + c.selector), timeout = c.timeoutMs ?? (c.action ? 2400 : 800);
	if (c.action === 'escape') {
		await page.keyboard.press('Escape');
		// Headless Chromium receives the key but has no browser chrome to unlock the pointer.
		await frame.evaluate(() => {
			if (document.pointerLockElement) Document.prototype.exitPointerLock.call(document);
		});
		await frame.waitForFunction(() => !document.pointerLockElement, null, {timeout});
		return;
	}
	if (c.action === 'click') return el.click({ timeout });
	if (c.action === 'move_pointer') {
		// Headless Chromium may send zero deltas while locked. Replay a fixed
		// relative event only after the application obtained real pointer lock.
		const locked = await frame.evaluate(({dx,dy}) => {
			const target = document.pointerLockElement;
			if (!target) return false;
			target.dispatchEvent(new MouseEvent('mousemove', {bubbles:true, movementX:dx, movementY:dy}));
			return true;
		}, {dx:c.dx,dy:c.dy});
		if (locked) return;
		const box = await el.boundingBox({timeout});
		if (!box) throw Error('No visible browser surface for pointer input.');
		const x = Math.round(box.x + Math.min(box.width, viewport.width) / 2);
		const y = Math.round(box.y + Math.min(box.height, viewport.height) / 2);
		await page.mouse.move(x, y);
		await page.mouse.move(Math.max(1, Math.min(viewport.width - 2, x + c.dx)),
			Math.max(1, Math.min(viewport.height - 2, y + c.dy)), {steps: 3});
		return;
	}
	if (c.action === 'press' || c.action === 'hold') {
		// A body without tabindex does not take focus from the parent frame.
		const temporaryTabIndex = c.selector==='body' && await el.evaluate(body=>{
			if (body.hasAttribute('tabindex') || body.isContentEditable) return false;
			body.setAttribute('tabindex','-1');
			return true;
		});
		try {
			if (c.action === 'press') return await el.press(c.value, {timeout});
			await el.focus({timeout});
			await page.keyboard.down(c.value);
			try { await delay(c.durationMs); } finally { await page.keyboard.up(c.value); }
		} finally {
			if (temporaryTabIndex) await el.evaluate(body=>{
				if (body.getAttribute('tabindex')==='-1') body.removeAttribute('tabindex');
			}).catch(()=>{});
		}
		return;
	}
	if (c.action === 'fill') return el.fill(c.value, { timeout });
	if (c.action === 'select') return el.selectOption({value:c.value}, { timeout });
	await el.count();
	if (['hidden', 'visible'].includes(c.assert)) return el.waitFor({ state: c.assert, timeout });
	if (c.assert === 'style') {
		const encoded = encodeURIComponent(JSON.stringify([c.selector, c.property, c.value]));
		return frame.locator('nevestyle=' + encoded).waitFor({ state: 'attached', timeout });
	}
	const end = Date.now() + timeout;
	let actual;
	if (c.assert === 'value' && /^#neve-state-check-\d$/.test(c.selector)) {
		await el.evaluate(node => {
			if (node.dataset.neveRenderProbe === 'true') node.dispatchEvent(new Event('neve-render-sample'));
		}, undefined, {timeout});
	}
	do {
		actual = c.assert === 'value' ? await el.inputValue({ timeout }) : (await el.innerText({ timeout })).trim();
		if (c.assert === 'contains' ? actual.includes(c.value) : actual === c.value) return;
		await delay(50);
	} while (Date.now() < end);
	throw Error('Assertion did not match: expected '+JSON.stringify(c.value.slice(0,100))+', observed '+JSON.stringify(actual.slice(0,100)));
}

async function observeControls(frame, visual = false) {
	// Observe only bounded fields in the opaque artifact frame, never evaluate model-supplied code.
	return frame.locator('nevecss=body').evaluate((body, visual) => {
		const controls=[], walker=document.createTreeWalker(body,NodeFilter.SHOW_ELEMENT);
		for(let i=0,n; i<3000 && controls.length<18 && (n=walker.nextNode()); i++) {
			if(!n.matches('button, input, select, textarea, a, canvas, [role="button"], [role="checkbox"], [role="status"]')) continue;
			const style=getComputedStyle(n), rect=n.getBoundingClientRect();
			if(!rect.width || !rect.height || style.visibility!=='visible' || style.opacity==='0') continue;
			const tag=n.tagName.toLowerCase(), id=n.id;
			const selector=/^[A-Za-z_][\w-]{0,79}$/.test(id)?'#'+id:undefined;
			const label=(n.getAttribute('aria-label') || n.getAttribute('placeholder') || n.firstChild?.nodeValue || '').slice(0,100).trim();
			const icons=n.matches('button,[role="button"]') ? [...n.querySelectorAll('svg')].slice(0,10) : [];
			const visibleIcons=icons.filter(icon=>icon.getClientRects().length && getComputedStyle(icon).visibility==='visible');
			controls.push({tag,selector,label,disabled:n.matches(':disabled,[aria-disabled="true"]'),
				...(icons.length?{visible_svg_count:visibleIcons.length}:{})});
		}
		const styles=[];
		if(visual) {
			const tags=new Map();
			const elements=document.createTreeWalker(body,NodeFilter.SHOW_ELEMENT);
			for(let i=0,n=body; i<3200 && n && styles.length<120; i++,n=elements.nextNode()) {
				if(!n.matches('body, header, main, section, nav, footer, canvas, button, input, article, h1, h2, p, [id], [class]')) continue;
				const order=tags.get(n.localName)??0;
				tags.set(n.localName,order+1);
				const box=n.getBoundingClientRect(), style=getComputedStyle(n);
				if(!box.width || !box.height || box.bottom<0 || box.right<0 || box.top>=innerHeight ||
					box.left>=innerWidth || style.visibility!=='visible' || style.opacity==='0') continue;
				const id=n.id ? '#'+n.id.slice(0,64) : n.localName+':'+order;
				const props=['color','background-color','background-image','font-size','font-weight','font-family',
					'letter-spacing','border-radius','border-top-width','border-top-color','box-shadow','text-shadow','padding',
					'gap','filter','backdrop-filter','display','align-items','justify-content'];
				styles.push([id,props.map(k=>style.getPropertyValue(k).slice(0,160)).join('|')]);
			}
		}
		let groups;
		const sample=document.documentElement.dataset.neveGroups;
		if(sample && sample.length<=48000) {
			try { groups=JSON.parse(sample); } catch { /* no usable measurement */ }
		}
		let instances;
		const placements=document.documentElement.dataset.neveInstances;
		if(placements && placements.length<=32000) {
			try { instances=JSON.parse(placements); } catch { /* no usable measurement */ }
		}
		return {controls, ...(visual?{styles}:{}), ...(Array.isArray(groups)?{groups}:{}),
			...(Array.isArray(instances)?{instances}:{})};
	},visual,{timeout:1200});
}

async function clickObservation(frame, selector) {
	return frame.locator('nevecss=body').evaluate((_, css) => {
		const target = document.querySelector(css), rect = target?.getBoundingClientRect();
		const describe = node => node ? node.localName + (node.id ? '#' + node.id.slice(0,64) : '') : null;
		return {target:describe(target),hit:rect ? describe(document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2)) : null};
	},selector,{timeout:600}).catch(()=>undefined);
}

export async function inspect({ html, checks, assets, entryPath, smokeStart, smokeCandidates, smokeKey, smokeLaunchKey, observe, visual }, signal) {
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
		const errors = [], errorLocations = [], failedChecks = [], interactions = [];
		const report = msg => {
			const s = String(msg).slice(0, 512);
			if (errors.length < 32 && !errors.includes(s)) errors.push(s);
		};
		page.on('pageerror', e => {
			report(e.message);
			if (errorLocations.length >= 8) return;
			const frames = [...String(e.stack ?? '').slice(0, 8192).matchAll(/https:\/\/artifact\.invalid\/([\w./-]+):(\d+):(\d+)/g)]
				.filter(m => !m[1].startsWith('neve-verified-vendor-') && m[1] !== 'three-r182.min.js')
				.slice(0, 4).map(([, path, line, column]) => `${path}:${line}:${column}`);
			if (frames.length) {
				const location = `${String(e.message).slice(0, 160)} (${frames.join(' <- ')})`.slice(0, 512);
				if (!errorLocations.includes(location)) errorLocations.push(location);
			}
		});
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
					if (url.origin === origin && req.url() === url.href && req.resourceType() === 'script')
						body ??= readBrowserModule(url.pathname);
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
		// An inline boot script can delay load and only throw near the end of startup.
		try {
			await frame.goto(entry, { waitUntil: 'load', timeout: 12500 });
		} catch (error) {
			if (stage !== 3 || !/Timeout \d+ms exceeded/.test(String(error.message))) throw error;
			// The isolated browser started and served the entry, but the artifact never finished loading.
			return { errors, errorLocations, failedChecks, interactions, startupStalled: true };
		}
		if (stage !== 3) throw Error('Artifact document not loaded');
		await delay(200);
		let smokeSelector, testedKey, testedLaunchKey;
		if (smokeStart && !checks.length && !errors.length) {
			const eligible=':not(form button):not([form]):not(:disabled):not([aria-disabled="true"]):not(a[href])';
			const controls = frame.locator('nevecss='+['button[id]','[role="button"][id]','[onclick][id]',...smokeCandidates]
				.map(selector=>selector+eligible).join(','));
			const count = await controls.count();
			if (count <= 24) {
				const visible = [];
				for (let i = 0; i < count && visible.length < 2; i++) {
					const button = controls.nth(i);
					if (await button.isVisible()) visible.push(button);
				}
				if (visible.length === 1) {
					const id = await visible[0].getAttribute('id');
					if (/^[A-Za-z_][\w-]{0,79}$/.test(id ?? '')) {
						smokeSelector = '#' + id;
						checks = [{selector:smokeSelector,action:'click'}];
						if (smokeKey) {
							testedKey=smokeKey;
							checks.push({selector:'body',action:'hold',value:smokeKey,durationMs:450});
						}
					}
				}
				if (!visible.length && smokeLaunchKey && await frame.locator('nevecss=canvas').first().isVisible()) {
					testedLaunchKey=smokeLaunchKey;
					checks=[{selector:'body',action:'hold',value:testedLaunchKey,durationMs:650}];
					if (smokeKey) {
						testedKey=smokeKey;
						checks.push({selector:'body',action:'hold',value:smokeKey,durationMs:450});
					}
				}
			}
		}
		const trace=[];
		// Trace interactive diagnostics only. Save a native trace on failure
		// inside the disposable browser profile, not in user storage.
		const tracingActions=observe && checks.some(c=>c.action) &&
			await context.tracing.start({snapshots:true,screenshots:true,sources:false}).then(()=>true,()=>false);
		let previous=observe && checks.some(c=>c.action) ? await observeControls(frame).catch(()=>undefined) : undefined;
		for (const [i, c] of checks.entries()) {
			signal.throwIfAborted();
			const label = '#' + (i + 1) + ' ' + (c.action ?? c.assert) + ' ' + c.selector;
			const tracing=observe && c.action;
			const errorStart=errors.length, locationStart=errorLocations.length;
			const hit=tracing && c.action==='click' ? await clickObservation(frame,c.selector) : undefined;
			let failed=false;
			try {
				await interact(frame, c, page);
				if (c.action) interactions.push(label);
			} catch (e) {
				failed=true;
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
			}
			if(tracing) {
				await delay(60);
				const after=await observeControls(frame).catch(()=>undefined);
				const difference=(a,b)=>a?.controls.filter(x=>!b?.controls.some(y=>JSON.stringify(y)===JSON.stringify(x))).slice(0,4)??[];
				trace.push({step:label,ok:!failed && errors.length===errorStart,...(hit?{hit_before:hit}:{}),shown:difference(after,previous),
					hidden:difference(previous,after),errors:errors.slice(errorStart,errorStart+2),locations:errorLocations.slice(locationStart,locationStart+2)});
				previous=after;
			}
			if(failed && c.action) break; // Later steps cannot assume this interaction happened.
		}
		await delay(200);
		// Let finite entry fades settle before sampling the page. Ignore looping
		// animations and never wait indefinitely for a frame on slow GPUs.
		if(!errors.length && !failedChecks.length) {
			await frame.locator('nevecss=body').evaluate(async body=>{
				const frameReady=new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
				const settle=async()=>{
					await frameReady;
					const fades=body.ownerDocument.getAnimations().slice(0,80).filter(a=>
						a.playState==='running' && a.effect?.getComputedTiming().endTime<=2000 &&
						a.effect.getKeyframes().some(k=>k.opacity!==undefined));
					await Promise.allSettled(fades.map(a=>a.finished));
				};
				await Promise.race([settle(),new Promise(resolve=>setTimeout(resolve,1600))]);
			},undefined,{timeout:2200}).catch(()=>{});
		}
		const observations=observe || visual?{...(await observeControls(frame,visual).catch(()=>undefined)),trace}:undefined;
		if(tracingActions) {
			const file=path.join(profile,'interaction.zip');
			const failed=errors.length || failedChecks.length;
			try {
				await context.tracing.stop(failed?{path:file}:{});
				if(failed) observations.playwright=await failureTimeline(file);
			} catch { /* A trace is supplemental. Keep the original diagnostics. */ }
		}
		const png = await page.screenshot({ type: 'png', timeout: 8000 });
		if (frame.url().split('#')[0] !== entry) report('Unexpected artifact navigation');
		return { errors, errorLocations, failedChecks, interactions, smokeSelector, smokeKey:testedKey, smokeLaunchKey:testedLaunchKey, observations, png: png.toString('base64') };
	} finally {
		signal.removeEventListener('abort', stop);
		try { await browser?.close(); } finally {
			await rm(profile, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 });
		}
	}
}
