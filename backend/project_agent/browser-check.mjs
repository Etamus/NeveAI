import { createHash } from 'node:crypto';

const MAX_BYTES = 4 * 1024 * 1024;
const MAX_PNG = 3 * 1024 * 1024;
const empty = (status, reason) => ({
	status, reason, errors: [], failedChecks: [], interactions: [], screenshot: null, screenshotHash: ''
});
const keys = new Set(['Enter', 'Space', 'Tab', 'Escape', 'Backspace', 'Delete', 'Home', 'End',
	'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight']);
const styles = new Set(['color', 'background-color', 'display', 'visibility', 'opacity', 'font-size',
	'font-weight', 'text-align', 'border-radius', 'width', 'height']);
const safePath = p => typeof p === 'string' && p.length <= 256 &&
	p.split('/').every(s => /^[a-zA-Z0-9_-][a-zA-Z0-9._-]*$/.test(s));

function request(html, checks, assets, entryPath) {
	if (typeof html !== 'string' || !html.trim() || !safePath(entryPath) || !/\.html?$/i.test(entryPath))
		throw Error('Invalid HTML or entryPath');
	if (!Array.isArray(assets) || assets.length > 64) throw Error('At most 64 local JS/CSS assets');
	let size = Buffer.byteLength(html);
	const paths = new Set();
	for (const a of assets) {
		if (!a || !safePath(a.path) || !/\.(?:js|mjs|css)$/i.test(a.path) ||
			a.path === 'three-r182.min.js' || paths.has(a.path) || typeof a.content !== 'string')
			throw Error('Invalid, duplicate or reserved asset path');
		paths.add(a.path);
		size += Buffer.byteLength(a.content);
	}
	if (size > MAX_BYTES) throw Error('HTML and assets exceed 4 MiB');
	if (!Array.isArray(checks) || checks.length > 16) throw Error('At most 16 browser checks');
	for (const [i, c] of checks.entries()) {
		const op = c?.action ?? c?.assert;
		if (!c || typeof c !== 'object' || Object.keys(c).some(k => !['selector', 'action', 'assert', 'value', 'property', 'timeoutMs'].includes(k)) ||
			('timeoutMs' in c && (!Number.isInteger(c.timeoutMs) || c.timeoutMs<100 || c.timeoutMs>4000)) ||
			typeof c.selector !== 'string' || !c.selector.trim() || c.selector.length > 256 ||
			c.selector.includes('>>') || ('action' in c) === ('assert' in c) ||
			!('action' in c ? ['click', 'fill', 'press'] : ['visible', 'hidden', 'text', 'value', 'style']).includes(op) ||
			(op === 'style' ? !styles.has(c.property) : 'property' in c) ||
			(['press', 'fill', 'text', 'value', 'style'].includes(op)
				? typeof c.value !== 'string' || c.value.length > 1024 : 'value' in c) ||
			(op === 'press' && !keys.has(c.value) && !/^[a-zA-Z0-9]$/.test(c.value)))
			throw Error('Invalid declarative check #' + (i + 1));
	}
	return { html, entryPath, assets: assets.map(({ path, content }) => ({ path, content })), checks };
}

function evidence(data) {
	for (const [key, limit] of [['errors', 32], ['failedChecks', 16], ['interactions', 16]]) {
		if (!Array.isArray(data[key]) || data[key].length > limit ||
			data[key].some(s => typeof s !== 'string' || s.length > 512)) throw Error('Invalid diagnostics');
	}
	const b64 = data.png;
	if (typeof b64 !== 'string' || b64.length > MAX_PNG * 4 / 3 || !/^[a-zA-Z0-9+/]+={0,2}$/.test(b64))
		throw Error('Invalid PNG frame');
	const png = Buffer.from(b64, 'base64');
	if (png.length < 33 || png.subarray(0, 8).toString('hex') !== '89504e470d0a1a0a' ||
		png.readUInt32BE(16) !== 960 || png.readUInt32BE(20) !== 640) throw Error('Invalid viewport PNG');
	return { status: data.errors.length || data.failedChecks.length ? 'failed' : 'passed', reason: '',
		errors: data.errors, failedChecks: data.failedChecks, interactions: data.interactions,
		screenshot: { mimeType: 'image/png', base64: b64 },
		screenshotHash: createHash('sha256').update(png).digest('hex') };
}

export async function runBrowserCheck(html, { signal, checks = [], assets = [], entryPath = 'index.html' } = {}) {
	let packet;
	try { packet = request(html, checks, assets, entryPath); } catch (e) {
		const r = empty('failed', e.message);
		(/check/i.test(e.message) ? r.failedChecks : r.errors).push(e.message);
		return r;
	}
	if (signal?.aborted) return empty('unavailable', 'Browser check aborted');
	if (process.platform !== 'win32' || process.arch !== 'x64')
		return empty('unavailable', 'Windows x64 Chromium sandbox unavailable');
	const deadline = AbortSignal.timeout(30_000);
	const stop = signal ? AbortSignal.any([signal, deadline]) : deadline;
	try {
		const { inspect } = await import('./browser-runtime.mjs');
		return evidence(await inspect(packet, stop));
	} catch (e) {
		const reason = stop.aborted ? (signal?.aborted ? 'Browser check aborted' : 'Browser deadline exceeded')
			: String(e.message).split('\n')[0].slice(0, 240);
		return empty('unavailable', reason || 'Isolated Chromium unavailable');
	}
}

export const checkHtmlInBrowser = ({ html, ...options }) => runBrowserCheck(html, options);
