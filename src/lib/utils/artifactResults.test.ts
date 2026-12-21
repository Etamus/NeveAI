import { describe, it, expect } from 'vitest';
import { editPreviewContext, extractArtifactResults, getConversationArtifacts, revisionDisplayName, generatedPreviewPlan, projectRevisionDownloadName, savedArtifactChoices } from './artifactResults';
import { previewEditTarget } from './artifactEditRequest';

describe('completed artifact results', () => {
	it('keeps the most recent complete raw document while the next one is being written', () => {
		const first = '<!doctype html><html><body><script>const literal="</html>";</script>First</body></html>';
		const draft = '<!doctype html><html><body>Second';
		const complete = draft + '</body></html>';
		for (const live of [false, true]) {
			expect(extractArtifactResults(first + draft, 'm', live)[0]?.content).toBe(first);
			expect(extractArtifactResults(first + complete, 'm', live)[0]?.content).toBe(complete);
		}
	});
	it('keeps the complete raw document while a second fenced version is incomplete', () => {
		const first = '<!doctype html><html><body>Complete</body></html>';
		const draft = '<!doctype html><html><body>Draft';
		const prefix = first + '\n\nSecond version:\n\n```html\n';
		for (const live of [true, false]) {
			expect(extractArtifactResults(prefix + draft, 'm', live)[0]?.rawHtml).toBe(first);
			expect(extractArtifactResults(prefix + draft + '\n```', 'm', live)[0]?.rawHtml).toBe(first);
			const full = draft + '</body></html>';
			expect(extractArtifactResults(prefix + full + '\n```', 'm', live)[0]?.rawHtml).toBe(full);
		}
	});
	it('does not pull standalone examples into a complete raw page', () => {
		const first = '<!doctype html><html><head></head><body><h1>Original</h1></body></html>';
		const examples = '\n\nExample:\n\n~~~html\n<p>Snippet</p>\n~~~\n'
			+ '~~~css\nh1 { display: none; }\n~~~\n'
			+ '~~~js\ndocument.body.textContent = "Unexpected";\n~~~';
		for (const live of [true, false]) {
			const result = extractArtifactResults(first + examples, 'm', live)[0];
			expect(result).toMatchObject({ content: first, rawHtml: first, rawCss: '', rawJs: '' });
			expect(result.files?.map(file => file.path)).toEqual(['index.html']);
		}
	});
	it('keeps explicitly named files available without injecting them into the source', () => {
		const first = '<!doctype html><html><head><link rel="stylesheet" href="styles.css"></head>'
			+ '<body><script type="module" src="main.js"></script></body></html>';
		const source = first + '\n\n~~~css styles.css\nbody { color: blue }\n~~~\n'
			+ '~~~js main.js\nimport "./helpers.js";\n~~~\n~~~js helpers.js\nexport const count = 1;\n~~~';
		const result = extractArtifactResults(source, 'm')[0];
		expect(result).toMatchObject({ content: first, rawHtml: first, rawCss: '', rawJs: '' });
		expect(result.files?.map(file => file.path)).toEqual(['index.html', 'styles.css', 'main.js', 'helpers.js']);
		const old = extractArtifactResults('~~~html index.html\n' + first + '\n~~~\n'
			+ '~~~css styles.css\nbody { color: blue }\n~~~', 'm')[0];
		expect(old.rawCss).toContain('color: blue');
		expect(old.files?.[0].explicitDependencies).toBeUndefined();
	});
	it('resolves an unnamed dependency only when linked and unambiguous', () => {
		const page = '<!doctype html><html><head><link rel="stylesheet" href="./styles.css?v=1"></head>'
			+ '<body><script src=main.js></script></body></html>';
		const css = '\n\n~~~css\nbody { color: blue }\n~~~\n';
		const js = '~~~js\nwindow.start = 1;\n~~~\n';
		const other = '~~~js\nwindow.start = 2;\n~~~\n';
		const named = '~~~js main.js\nwindow.start = 3;\n~~~';
		const paths = (input: string) => extractArtifactResults(input, 'm')[0].files?.map(file => file.path);
		expect(paths(page + css + js)).toEqual(['index.html', 'styles.css', 'main.js']);
		expect(paths(page + css + js + other)).toEqual(['index.html', 'styles.css']);
		expect(extractArtifactResults(page + css + js + named, 'm')[0].files)
			.toContainEqual({ path: 'main.js', language: 'js', content: 'window.start = 3;' });
		const noLinks = page.replace('<link', '<!--<link').replace('v=1">', 'v=1">-->')
			.replace('<script src=main.js>', '<script type="application/json" src=main.js>');
		expect(paths(noLinks + css + js)).toEqual(['index.html']);
	});
	it('previews raw HTML while its document is streaming', () => {
		const source = 'Here is the file:\n<!doctype html><html><body><h1>Visible before completion</h1>';
		expect(extractArtifactResults(source, 'm', true)[0]).toMatchObject({
			id: 'm:html', live: true, rawHtml: expect.stringContaining('Visible before completion')
		});
		expect(extractArtifactResults(source, 'm', false)).toEqual([]);
	});
	it('offers unopened, previewable saved files only from the current branch', () => {
		const file = { id:'board', name:'Board.html', generated:true, source:'artifact-edit' };
		const history = {currentId:'open', messages:{
			open:{id:'open',parentId:null,role:'assistant',files:[file,{...file,id:'text',name:'note.txt'}]},
			alternate:{id:'alternate',parentId:null,role:'assistant',files:[{...file,id:'other'}]}
		}};
		const [choice, ...rest] = savedArtifactChoices(history, new Set());
		expect(rest).toEqual([]);
		expect(choice).toMatchObject({id:'open:file:board',name:'Board.html'});
		expect(choice.read('<h1>Board</h1>')).toMatchObject({id:choice.id,content:'<h1>Board</h1>'});
		expect(savedArtifactChoices(history, new Set([choice.id]))).toEqual([]);
	});
	it('rebuilds only the literal target project, not other turns or synthesized previews', () => {
		const source = '<link href="theme.css"><script src="ui.js"></script>';
		const reply = {id:'chosen', role:'assistant', content:['```html index.html',source,'```',
			'```css theme.css','.box{}','```','```js ui.js','run();','```'].join('\n')};
		const unrelated = {...reply, id:'other', content:'```js secret.js\nsecret();\n```'};
		const history = {messages:{chosen:reply, other:unrelated}};
		const [card] = extractArtifactResults(reply.content, reply.id);
		const target = previewEditTarget(card, reply.id);
		const turn = {parentId:reply.id, artifact_edit_preview_id:card.id};
		const context = {preview_entry:'index.html',preview_target:'index.html',preview_files:[
			{path:'index.html',content:source},{path:'theme.css',content:'.box{}'},{path:'ui.js',content:'run();'}]};
		expect(editPreviewContext(history, turn, target)).toEqual(context);
		expect(editPreviewContext(history, turn, {...target, mode:'edit', instruction:'Rename'})).toEqual(context);
		expect(editPreviewContext(history, turn, {...target, source:card.content})).toBeUndefined();
		expect(editPreviewContext(history, {...turn,parentId:'other'}, target)).toBeUndefined();
		expect(editPreviewContext(history, {...turn,artifact_edit_preview_id:'other:html'}, target)).toBeUndefined();
		expect(turn).not.toHaveProperty('preview_files');
	});
	it('uses the original title only for placeholder revision names; metadata never renames the file', () => {
		const target = {name:'artifact.html', source:'<title>Saved board</title>'};
		const history = {messages:{u:{role:'user',artifact_edit:target}}};
		const reply = {parentId:'u'};
		const file = {generated:true,source:'artifact-edit',name:'artifact.html'};
		expect(revisionDisplayName(history, reply, file)).toBe('Saved board');
		expect(revisionDisplayName(history, reply, {...file,name:'dashboard.html'})).toBe('dashboard.html');
		expect(revisionDisplayName(history, reply, {...file,display_name:'New board'})).toBe('New board');
		expect(revisionDisplayName(history, reply, {...file,source:'file-generation'})).toBeUndefined();
		expect(file.name).toBe('artifact.html');
		expect(target.name).toBe('artifact.html');
	});
	it('follows a renamed revision back to the original entry on a second edit', () => {
		const source = '<link href="theme.css">';
		const first = {generated:true,source:'artifact-edit',id:'file1',name:'Board.html',edit_source_name:'artifact.html'};
		const next = {...first,id:'file2',edit_source_name:'Board.html'};
		const messages = {
			a:{id:'a',role:'assistant',content:['```html index.html',source,'```','```css theme.css','.box{}','```'].join('\n')},
			u:{id:'u',role:'user',artifact_edit_owner:'u',artifact_edit:{message_id:'a',name:'artifact.html',source}},
			b:{id:'b',role:'assistant',parentId:'u',files:[first],content:'Revised.'},
			v:{id:'v',role:'user',artifact_edit_owner:'v',artifact_edit:{message_id:'b',name:'Board.html',source:'First revision'}},
			c:{id:'c',role:'assistant',parentId:'v',files:[next],content:'Revised again.'}
		};
		const preview = generatedPreviewPlan({messages}, messages.c, next)?.('Second revision');
		expect(preview?.filename).toBe('Board.html');
		expect(preview?.files?.map(f => [f.path,f.content])).toEqual([['index.html','Second revision'],['theme.css','.box{}']]);
		expect(editPreviewContext({messages}, {parentId:'c',artifact_edit_preview_id:preview!.id},
			previewEditTarget(preview!, 'c'))).toEqual({preview_entry:'index.html', preview_target:'index.html',
				preview_files:[{path:'index.html',content:'Second revision'},{path:'theme.css',content:'.box{}'}]});
	});
	it('uses the full saved revision for project downloads without changing older single-file downloads', () => {
		const file = {id:'output', name:'input.js', generated:true, source:'artifact-edit', coding_project:{
			entry:'pages/dashboard.html',target:'pages/input.js',bundled:true,
			siblings:[{path:'pages/dashboard.html',content:'<script src="./input.js"></script>'},{path:'pages/rate.js',content:'export const rate=2;'}]
		}};
		const preview = generatedPreviewPlan({}, {id:'reply'}, file)?.('import {rate} from "./rate.js";');
		expect(preview?.projectDownloadName).toBe('dashboard.html');
		expect(preview?.files?.find(f=>f.path==='pages/rate.js')?.content).toBe('export const rate=2;');
		expect(projectRevisionDownloadName({...file,coding_project:{...file.coding_project,bundled:false}})).toBeUndefined();
		expect(projectRevisionDownloadName({...file,coding_project:{...file.coding_project,entry:'../private.html'}})).toBeUndefined();
	});
	it('detects raw documents without duplicating their scripts or styles', () => {
		const html =
			'<!DOCTYPE html><html lang="pt-BR"><head><style>body{color:red}</style></head><body><script>window.demo=1</script></body></html>';
		expect(extractArtifactResults(html)[0].content).toBe(html);
		expect(extractArtifactResults('<svg viewBox="0 0 10 10"></svg>')[0].type).toBe('svg');
	});
	it('retains only valid explicit previews on the current branch', () => {
		const preview = extractArtifactResults('```html\n<h1>Incomplete</h1>\n```', 'a')[0];
		const history = {
			currentId: 'a',
			messages: {
				a: {
					id: 'a',
					role: 'assistant',
					parentId: null,
					content: '```html\n<h1>Incomplete</h1>\n',
					done: true
				}
			}
		};
		expect(getConversationArtifacts(history, [preview])).toEqual([{ ...preview, live: false }]);
		history.messages.a.content = 'Replaced';
		expect(getConversationArtifacts(history, [preview])).toEqual([]);
	});
	it('combines HTML, CSS and JS into one downloadable preview', () => {
		const [result] = extractArtifactResults(
			'```html\n<h1>Hello</h1>\n```\n```css\nh1{color:red}\n```\n```js\ndocument.title="Demo"\n```',
			'a'
		);
		expect(result.filename).toBe('artifact.html');
		expect(result.content).toContain('<h1>Hello</h1>');
		expect(result.content).toContain('h1{color:red}');
		expect(result.content).toContain('document.title="Demo"');
	});
	it('preserves full documents and inserts dependencies inside them', () => {
		const [result] = extractArtifactResults(
			'```html\n<html lang="pt"><head></head><body>Demo</body></html>\n```\n```css\nbody{color:red}\n```'
		);
		expect(result.content.match(/<html/g)).toHaveLength(1);
		expect(result.content.indexOf('<style>')).toBeLessThan(result.content.indexOf('</head>'));
	});
	it('excludes reasoning, ordinary code and nonvisual responses', () => {
		expect(
			extractArtifactResults(
				'<details type="reasoning"><summary>Thought</summary>\n```html\n<h1>Hidden</h1>\n```\n</details>'
			)
		).toEqual([]);
		for (const content of ['Hello', '```python\nprint("hello")\n```', '```css\nbody{}\n```'])
			expect(extractArtifactResults(content)).toEqual([]);
	});
	it('keeps SVG previews separate', () => {
		const results = extractArtifactResults(
			'```svg\n<svg viewBox="0 0 20 20"></svg>\n```\n```xml\n<svg></svg>\n```',
			'a'
		);
		expect(results).toHaveLength(2);
		expect(results.every((result) => result.type === 'svg')).toBe(true);
		expect(results[0].id).not.toBe(results[1].id);
	});
	it('uses only completed assistant messages on the active branch', () => {
		const code = '```html\n<h1>Demo</h1>\n```';
		const history = {
			currentId: 'b',
			messages: {
				a: { id: 'a', parentId: null, role: 'user', content: code },
				b: { id: 'b', parentId: 'a', role: 'assistant', content: code, done: true },
				c: { id: 'c', parentId: 'a', role: 'assistant', content: code, done: true }
			}
		};
		expect(getConversationArtifacts(history).map((result) => result.id)).toEqual(['b:html']);
		history.messages.b.done = false;
		expect(getConversationArtifacts(history)).toEqual([]);
	});
	it('includes the new live response only for an active panel, regardless of the old selection', () => {
		const content = '```html\n<h1>Next request</h1>\n';
		const history = {
			currentId: 'next',
			messages: {
				old: { id: 'old', role: 'assistant', parentId: null, content: content + '```', done: true },
				next: { id: 'next', role: 'assistant', parentId: 'old', content, done: false }
			}
		};
		expect(getConversationArtifacts(history, [], 'old:html').map((entry) => entry.id)).toEqual([
			'old:html'
		]);
		expect(
			getConversationArtifacts(history, [], 'old:html', true).map((entry) => entry.id)
		).toEqual(['old:html', 'next:html']);
	});
	it('keeps the selected preview while its replacement is waiting, but not across chats or after completion', () => {
		const previous = extractArtifactResults('```html\n<h1>Previous</h1>\n```', 'reply')[0];
		const history = {
			currentId: 'reply',
			messages: {
				reply: { id: 'reply', role: 'assistant', parentId: null, content: '', done: false }
			}
		};
		expect(getConversationArtifacts(history, [previous], previous.id, true)).toEqual([
			{ ...previous, live: false }
		]);
		history.messages.reply.done = true;
		expect(getConversationArtifacts(history, [previous], previous.id, true)).toEqual([]);
		expect(
			getConversationArtifacts(
				{
					currentId: 'other',
					messages: { other: { id: 'other', role: 'assistant', content: '', done: false } }
				},
				[previous],
				previous.id,
				true
			)
		).toEqual([]);
	});
});
