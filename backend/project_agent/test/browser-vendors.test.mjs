import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { copyFile, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';
import { runInNewContext } from 'node:vm';
import { localBrowserModuleUrl, readBrowserModule, resolveBrowserVendor } from '../browser-vendors.mjs';
import { offlinePreview } from '../offline-preview.mjs';

const cdnjs = 'https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js';
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');

test('pinned ESM imports rewrite without enabling arbitrary or non-canonical resources', () => {
	const root = 'https://cdn.jsdelivr.net/npm/three@0.160.0/';
	const main = localBrowserModuleUrl(root + 'build/three.module.js');
	const addons = localBrowserModuleUrl(root + 'examples/jsm/');
	assert.match(readBrowserModule(main), /REVISION = '160'/);
	assert.match(readBrowserModule(addons + 'controls/OrbitControls.js'), /class OrbitControls/);
	for (const value of [root + 'build/three.module.js?v=1', root + 'examples/jsm/../../build/three.module.js',
		root + 'examples/jsm/%2e%2e/library.js', root.replace('0.160.0','latest') + 'build/three.module.js',
		root.replace('cdn.jsdelivr.net','cdn.jsdelivr.net.invalid') + 'build/three.module.js']) {
		assert.equal(localBrowserModuleUrl(value), null);
	}
	assert.equal(readBrowserModule(addons + '../../package.json'), undefined);
	assert.equal(readBrowserModule(addons + 'missing.js'), undefined);
	const source = '<script type="importmap">{\n"imports":{"three":"' + root + 'build/three.module.js",\n'
		+ '"three/addons/":"' + root + 'examples/jsm/", "other":"https://invalid.example/main.js"}}\n</script>';
	const {html} = offlinePreview(source, {});
	assert.ok(html.includes(main));
	assert.ok(html.includes(addons));
	assert.ok(html.includes('https://invalid.example/main.js'));
	assert.equal(source.split('\n').length, html.split('\n').length);
});

test('exact URLs return the official classic build, not an ES module or shim', async () => {
	for (const url of [cdnjs, 'https://unpkg.com/three@0.128.0/build/three.min.js',
		'https://cdn.jsdelivr.net/npm/three@0.128.0/build/three.min.js']) {
		const { body, contentType } = resolveBrowserVendor(url);
		assert.equal(contentType, 'text/javascript; charset=utf-8');
		assert.ok(Buffer.isBuffer(body));
		assert.equal(body.length, 603445);
		assert.equal(sha256(body), '9274bbcec8d96168626c732b5d31c775aa8cfb7eaa0599bec0c175908a2c1ce2');
	}
	const context = {};
	runInNewContext(resolveBrowserVendor(cdnjs).body.toString('utf8'), context);
	assert.equal(context.THREE.REVISION, '128');
	assert.equal(sha256(await readFile(new URL('../vendors/three-r128/LICENSE', import.meta.url))),
		'7dddf7c5b8fd10ee654db8857d75d104b5557889aa5a91fc4ca545ea7c07062f');
});

test('no URL normalization, implicit versions, modules or local path lookup', () => {
	for (const url of [null, new URL(cdnjs), ' ' + cdnjs, cdnjs + '?v=128', cdnjs + '#',
		cdnjs.replace('https:', 'http:'), cdnjs.replace('https:', ''), cdnjs.replace('.com/', '.com:443/'),
		cdnjs.replace('.com/', '.com.invalid/'), cdnjs.replace('r128', 'r182'),
		cdnjs.replace('/r128/', '/r128/./'), cdnjs.replace('three.min.js', 'three.module.js'),
		'https://unpkg.com/three/build/three.min.js', 'https://cdn.jsdelivr.net/npm/three@latest/build/three.min.js',
		'three-r182.min.js', 'https://artifact.invalid/three-r182.min.js', 'file:///three.min.js']) {
		assert.equal(resolveBrowserVendor(url), null, String(url));
	}
});

test('missing or modified distribution fails closed; unknown URLs need no assets', async t => {
	const dir = await mkdtemp(join(tmpdir(), 'neve-browser-vendor-'));
	t.after(() => rm(dir, { recursive: true, force: true }));
	const modulePath = join(dir, 'browser-vendors.mjs');
	await copyFile(new URL('../browser-vendors.mjs', import.meta.url), modulePath);
	const { resolveBrowserVendor: isolated } = await import(pathToFileURL(modulePath).href);
	assert.equal(isolated(cdnjs + '?'), null);
	assert.throws(() => isolated(cdnjs), { code: 'ENOENT' });
	const dest = join(dir, 'vendors', 'three-r128');
	await mkdir(dest, { recursive: true });
	const bytes = resolveBrowserVendor(cdnjs).body;
	bytes[bytes.length - 1] ^= 1;
	await writeFile(join(dest, 'three.min.js'), bytes);
	assert.throws(() => isolated(cdnjs), /Integrity check failed/);
});
