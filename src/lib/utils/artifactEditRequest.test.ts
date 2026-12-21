import { describe, expect, it } from 'vitest';
import { maxEditFileBytes, previewEditTarget, readableEditFile, readEditFile } from './artifactEditRequest';
import { artifactEditTarget } from './chatIntegration';

describe('selected artifact edit source', () => {
	it('admits explicit edits only with a validated extension and nonblank instruction', () => {
		const target = { message_id:'reply', source:'unchanged', mode:'edit', instruction:' change <$literally> ' };
		for (const ext of ['html','HTM','css','js','jsx','ts','tsx','mjs','cjs','svg','json',
			'py','go','java','rs','cpp','cs','rb','php','sh','ps1']) {
			const edit = {...target, name:'result.'+ext};
			expect(artifactEditTarget(edit)).toEqual(edit);
		}
		for (const name of ['captions.srt','main.py.exe','result.js.zip','Makefile','table.xlsx','page.docx'])
			expect(artifactEditTarget({...target, name})).toBeUndefined();
		for (const instruction of [undefined, null, '   ', 123])
			expect(artifactEditTarget({...target, name:'main.js', instruction})).toBeUndefined();
	});
	it('uses original entry source even for broken multi-file modules; never a compiled wrapper or manifest', () => {
		const item = { id:'a:html', type:'iframe' as const, entry:'App.tsx', filename:'artifact.html',
			content:'preview wrapper', files:[{path:'App.tsx', language:'tsx', content:'  const app = 1;\n'}] };
		expect(previewEditTarget(item, 'a')).toEqual({ name:'App.tsx', message_id:'a', source:item.files[0].content, language:'tsx' });
		const files = [...item.files, { path:'theme.css', language:'css', content:'.accent {}' }];
		expect(previewEditTarget({...item, files}, 'a').source).toBe(item.files[0].content);
		files[0] = {...files[0], content:'const x = ;'};
		expect(previewEditTarget({...item, files}, 'a')).toEqual({message_id:'a', name:'App.tsx', source:'const x = ;', language:'tsx'});
		expect(item.content).toBe('preview wrapper');
	});
	it('checks file name and MIME, not just the text claim', () => {
		for (const [name, mime] of [['pic.png','text/plain'], ['report.pdf','application/pdf'], ['note.txt','image/jpeg']])
			expect(readableEditFile(name, mime)).toBe(false);
		expect(readableEditFile('data.JSON','application/json; charset=utf-8')).toBe(true);
		expect(readableEditFile('script.py','application/octet-stream')).toBe(true);
		expect(readableEditFile('Makefile','application/octet-stream')).toBe(true);
		expect(readableEditFile('report.custom','application/x-custom')).toBe(true);
	});
	it('rejects partial, oversized, binary and invalid UTF-8 responses', async () => {
		for (const response of [
			new Response('partial', {status:206}), new Response('x', {headers:{'content-type':'application/zip'}}),
			new Response('x', {headers:{'content-length':String(maxEditFileBytes + 1)}}),
			new Response(Uint8Array.of(65,0,66)), new Response(Uint8Array.of(0xff)), new Response('%PDF-1.2')
		]) await expect(readEditFile(response,'note.txt')).rejects.toThrow();

		let cancelled = false;
		const stream = new ReadableStream({pull(c) { c.enqueue(new Uint8Array(65536).fill(65)); }, cancel() { cancelled = true; }});
		await expect(readEditFile(new Response(stream), 'large.txt')).rejects.toThrow();
		expect(cancelled).toBe(true);
	});
	it('reads the complete bounded content including whitespace and split UTF-8 characters', async () => {
		const bytes = new TextEncoder().encode('  olá\r\n');
		const stream = new ReadableStream({start(c) { c.enqueue(bytes.slice(0,5)); c.enqueue(bytes.slice(5)); c.close(); }});
		expect(await readEditFile(new Response(stream), 'note.txt')).toBe('  olá\r\n');
		expect((await readEditFile(new Response('x'.repeat(maxEditFileBytes)), 'note.txt')).length).toBe(maxEditFileBytes);
	});
});
