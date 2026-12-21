// Installer/ship test only. Run as a module on stdin with cwd at the package.
import assert from 'node:assert/strict';
import { existsSync, readFileSync, realpathSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

assert.equal(process.platform, 'win32');
assert.equal(process.arch, 'x64');
const modules = realpathSync('node_modules');
const manifest = JSON.parse(readFileSync('package.json', 'utf8'));
const expected = ['@babel/parser', '@earendil-works/pi-agent-core', '@earendil-works/pi-ai', '@sinclair/typebox', '@vscode/tree-sitter-wasm', 'css-tree', 'eslint', 'parse5', 'playwright-core', 'saxes', 'three-r160'];
for (const grammar of Object.values(manifest.sourceGrammars)) {
	assert.ok(existsSync(path.join(modules, '@vscode/tree-sitter-wasm/wasm', 'tree-sitter-' + grammar + '.wasm')));
}
assert.deepEqual(Object.keys(manifest.dependencies).sort(), expected);
for (const name of Object.keys(manifest.dependencies)) {
	const entry = realpathSync(fileURLToPath(import.meta.resolve(name)));
	assert.ok(entry.startsWith(modules + path.sep), name + ' resolved outside the agent package');
	await import(name);
}

const { Linter } = await import('eslint');
assert.equal(new Linter().verify('const n = 42;', { parserOptions: { ecmaVersion: 2022 } }).length, 0);
assert.equal((await import('css-tree')).parse('p { color: red }').type, 'StyleSheet');
assert.equal((await import('parse5')).parseFragment('<p>offline</p>').childNodes[0].tagName, 'p');
assert.equal((await import('three-r160')).REVISION, '160');
assert.equal(typeof (await import('three-r160/addons/controls/OrbitControls.js')).OrbitControls, 'function');
