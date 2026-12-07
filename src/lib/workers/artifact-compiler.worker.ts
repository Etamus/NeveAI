import { build, initialize } from 'esbuild-wasm';
import wasmURL from 'esbuild-wasm/esbuild.wasm?url';
import { normalizeArtifactPath } from '../utils/artifacts/path';
import { mappedArtifactImport } from '../utils/artifacts/importMap';
import type { CompileRequest } from '../utils/artifacts/types';

const ready = initialize({ wasmURL, worker: false });
// Only the parser's actual error site may be replaced. Identical text in a JS
// string, comment or template literal must survive even on a recovered page.
function emptyServerData(source: string, diagnostic: import('esbuild-wasm').Message | undefined) {
	const at = diagnostic?.location;
	if (!at || at.file !== '__preview_entry.tsx' || diagnostic.text !== 'Expected identifier but found "?"') return;
	const lines = source.split('\n');
	const line = lines[at.line - 1];
	if (!line || !/^[ \t]*(?:const|let|var)\s+[\w$]+[ \t]*=[ \t]*$/.test(line.slice(0, at.column - 1))) return;
	const rhs = line.slice(at.column - 1);
	const data = /^<\?!=\s*(?:[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*|JSON\.stringify\(\s*[A-Za-z_$][\w$]*\s*\))\s*\?>(?=[ \t]*;?[ \t]*(?:\/\/[^\n]*)?\r?$)/.exec(rhs);
	if (!data) return;
	lines[at.line - 1] = line.slice(0, at.column - 1) + '{}' + rhs.slice(data[0].length);
	return lines.join('\n');
}

let queue = Promise.resolve();
self.onmessage = ({ data }: MessageEvent<CompileRequest>) => {
	queue = queue.then(async () => {
		try {
			await ready;
			const files = new Map(data.files.map((file) => [file.path, file]));
			const entry =
				data.scripts.join('\n') +
				(data.react && !data.scripts.length
					? `\nimport * as app from ${JSON.stringify('./' + data.entry)}; export { app };`
					: '');
			const compile = (contents: string) => build({
				stdin: {
					contents,
					loader: 'tsx',
					sourcefile: '__preview_entry.tsx',
					resolveDir: '/'
				},
				bundle: true,
				write: false,
				format: 'esm',
				platform: 'browser',
				target: 'es2022',
				jsx: 'automatic',
				jsxImportSource: 'react',
				outfile: '/preview.js',
				logLevel: 'silent',
				define: { 'process.env.NODE_ENV': '"production"' },
				plugins: [
					{
						name: 'artifact-files',
						setup(api) {
							api.onResolve({ filter: /.*/ }, (args) => {
								if (/^(?:react(?:\/.*)?|react-dom(?:\/.*)?)$/.test(args.path))
									return { path: args.path, external: true };
								const request = mappedArtifactImport(args.path, data.imports);
								if (/^https?:\/\//.test(request)) return { path: request, external: true };
								if (/^(?:node:|file:|data:|javascript:)/i.test(request))
									return { errors: [{ text: 'Unsupported import: ' + request }] };
								const relative =
									request.startsWith('.') || request.startsWith('/') || request.startsWith('@/');
								if (!relative)
									return {
										path: `https://esm.sh/${request}?external=react,react-dom`,
										external: true
									};
								const directory = args.importer.includes('/')
									? args.importer.slice(0, args.importer.lastIndexOf('/') + 1)
									: '';
								const path = normalizeArtifactPath(
									request.startsWith('.') ? directory + request : request
								);
								const resolved = [
									path,
									...[
										'.tsx',
										'.ts',
										'.jsx',
										'.js',
										'.css',
										'.json',
										'/index.tsx',
										'/index.ts',
										'/index.jsx',
										'/index.js'
									].map((extension) => path + extension)
								].find((path) => files.has(path));
								return resolved
									? { path: resolved, namespace: 'artifact' }
									: { errors: [{ text: 'Missing file: ' + path }] };
							});
							api.onLoad({ filter: /.*/, namespace: 'artifact' }, (args) => {
								const file = files.get(args.path)!;
								const implicitApp =
									data.react && args.path === data.entry
										? '\nexport const __neveDefault = typeof App !== "undefined" ? App : typeof Component !== "undefined" ? Component : undefined;'
										: '';
								return {
									contents: file.content + implicitApp,
									loader: file.path.endsWith('.module.css')
										? 'local-css'
										: file.language === 'js' && data.react
											? 'jsx'
											: (file.language as any)
								};
							});
						}
					}
				]
			});
			let source = entry;
			let result: Awaited<ReturnType<typeof compile>>;
			for (let attempt = 0; ; attempt++) {
				try {
					result = await compile(source);
					break;
				} catch (error) {
					const patched = data.previewAppsScriptData && attempt < 4 &&
						emptyServerData(source, error.errors?.[0]);
					if (!patched) throw error;
					source = patched;
				}
			}
			self.postMessage({
				id: data.id,
				js: result.outputFiles.find((file) => file.path.endsWith('.js'))?.text ?? '',
				css: result.outputFiles.find((file) => file.path.endsWith('.css'))?.text ?? ''
			});
		} catch (error) {
			self.postMessage({ id: data.id, error: error.errors?.[0]?.text ?? String(error) });
		}
	});
};
