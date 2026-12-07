import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';

const classicR128 = new Set([
	'https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js',
	'https://unpkg.com/three@0.128.0/build/three.min.js',
	'https://cdn.jsdelivr.net/npm/three@0.128.0/build/three.min.js'
]);
const file = new URL('./vendors/three-r128/three.min.js', import.meta.url);
const sha256 = '9274bbcec8d96168626c732b5d31c775aa8cfb7eaa0599bec0c175908a2c1ce2';

// Pass the original URL string, before normalization or removal of query/fragment.
export function resolveBrowserVendor(url) {
	if (!classicR128.has(url)) return null;
	const body = readFileSync(file);
	if (createHash('sha256').update(body).digest('hex') !== sha256)
		throw new Error('Integrity check failed for vendored three.js r128');
	return { body, contentType: 'text/javascript; charset=utf-8' };
}
