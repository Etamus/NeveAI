import { createHash } from 'node:crypto';
import { readFileSync, realpathSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, resolve, sep } from 'node:path';

const classicR128 = new Set([
	'https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js',
	'https://unpkg.com/three@0.128.0/build/three.min.js',
	'https://cdn.jsdelivr.net/npm/three@0.128.0/build/three.min.js'
]);
const file = new URL('./vendors/three-r128/three.min.js', import.meta.url);
const sha256 = '9274bbcec8d96168626c732b5d31c775aa8cfb7eaa0599bec0c175908a2c1ce2';
const r160Cdn = /^https:\/\/(?:cdn\.jsdelivr\.net\/npm\/|unpkg\.com\/)three@0\.160\.0\//;
const r160Path = '/.neve-vendor/three-r160/';
const moduleFile = /^(?:build\/three\.module\.js|examples\/jsm\/(?:[\w-]+\/)*[\w.-]+\.js)$/;
const require = createRequire(import.meta.url);
let moduleRoot;

export function localBrowserModuleUrl(url) {
	if (typeof url !== 'string' || !r160Cdn.test(url)) return null;
	const path = url.replace(r160Cdn, '');
	return path === 'examples/jsm/' || moduleFile.test(path) ? r160Path + path : null;
}

export function readBrowserModule(path) {
	if (!path.startsWith(r160Path)) return undefined;
	const local = path.slice(r160Path.length);
	if (!moduleFile.test(local)) return undefined;
	try {
		moduleRoot ??= realpathSync(resolve(dirname(require.resolve('three-r160')), '..'));
		const target = realpathSync(resolve(moduleRoot, local));
		if (target.startsWith(moduleRoot + sep)) return readFileSync(target, 'utf8');
	} catch (error) {
		if (!['ENOENT', 'MODULE_NOT_FOUND'].includes(error.code)) throw error;
	}
}

// Pass the original URL string, before normalization or removal of query/fragment.
export function resolveBrowserVendor(url) {
	if (!classicR128.has(url)) return null;
	const body = readFileSync(file);
	if (createHash('sha256').update(body).digest('hex') !== sha256)
		throw new Error('Integrity check failed for vendored three.js r128');
	return { body, contentType: 'text/javascript; charset=utf-8' };
}
