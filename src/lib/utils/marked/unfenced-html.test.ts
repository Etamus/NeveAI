import { describe, expect, it } from 'vitest';
import { createChatMarkdownParser, lexChatMarkdown } from './chat-lexer';
import { appendUnfencedHtmlDocuments, leadingUnfencedHtmlDocuments, unfencedHtmlDocument } from './unfenced-html';

const fence = '```';
const reasoning = '<details type="reasoning" done="true">\n<summary>Thinking</summary>\n'
	+ '&gt; ' + fence + 'html\n&gt; &lt;html&gt;\n&gt; ' + fence + '\n</details>';
const opening = '<!DOCTYPE html>\r\n<html lang="pt-BR">';
const html = [
	opening, '<head><title>Test</title></head>', '<body><pre>{{user}} &amp;</pre>',
	'<script type="module">', 'const literal = \x60', '~~~', '\\`\\`\\`', '\x60;', '</script>',
	'</body>', '</html>'
].join('\r\n');

describe('unfenced HTML assistant responses', () => {
	it.each(['\n```', '\r\n  ~~~~ \r\n', '\n\n````\n'])('ignores only a lone closing marker: %j', closer => {
		const { prefix, documents, suffix } = leadingUnfencedHtmlDocuments(reasoning + '\n' + html + closer);
		const tokens = appendUnfencedHtmlDocuments(lexChatMarkdown(prefix), documents, lexChatMarkdown(suffix));
		expect(tokens.map(t => t.type)).toEqual(['details', 'code']);
		expect(tokens[1]).toMatchObject({ text: html, complete: true });
	});

	it('retains a real follow-up code block, including an unlabelled one', () => {
		const { prefix, documents, suffix } = leadingUnfencedHtmlDocuments(html + '\n```\nsecond\n```');
		const tokens = appendUnfencedHtmlDocuments(lexChatMarkdown(prefix), documents, lexChatMarkdown(suffix));
		expect(tokens.at(-1)).toMatchObject({ type:'code', text:'second' });
	});

	it('keeps structured details separate and renders one byte-preserving code token', () => {
		const source = reasoning + '\n' + html;
		const document = unfencedHtmlDocument(source);
		expect(document).toEqual({ prefix: reasoning + '\n', code: html, complete: true, suffix: '' });
		const prefix = lexChatMarkdown(document!.prefix);
		const tokens = appendUnfencedHtmlDocuments(prefix, [document!]);
		expect(tokens.map(t => t.type)).toEqual(['details', 'code']);
		expect(tokens[0]).toBe(prefix[0]);
		expect(tokens.links).toBe(prefix.links);
		expect(tokens[1]).toMatchObject({ raw: html, text: html, lang: 'html', unfencedHtml: true });
		expect(prefix).toHaveLength(1);
	});

	it('keeps one code block during streaming and preserves literal fence-looking lines', () => {
		const parse = createChatMarkdownParser();
		const full = reasoning + '\n' + html;
		for (let index = reasoning.length + 1 + opening.length; index <= full.length; index++) {
			const snapshot = full.slice(0, index);
			const document = unfencedHtmlDocument(snapshot)!;
			const tokens = appendUnfencedHtmlDocuments(parse(document.prefix, true), [document]);
			expect(tokens.map(t => t.type)).toEqual(['details', 'code']);
			expect(tokens.at(-1)?.raw).toBe(snapshot.slice(reasoning.length + 1));
		}
		expect(unfencedHtmlDocument('<HTML><BODY>loading')?.code).toBe('<HTML><BODY>loading');
	});

	it('preserves a final response cut off mid-script without adding closing tags', () => {
		const cutOff = opening + '\n<head></head>\n<body><script>\nconst grid = [{ x: 3,';
		const document = unfencedHtmlDocument(reasoning + '\n' + cutOff)!;
		const tokens = appendUnfencedHtmlDocuments(lexChatMarkdown(document.prefix), [document]);
		expect(tokens.map(t => t.type)).toEqual(['details', 'code']);
		expect(tokens.at(-1)).toMatchObject({ lang: 'html', raw: cutOff, text: cutOff });
		expect(unfencedHtmlDocument('<html> is the root element.')).toBeNull();
	});

	it('keeps a complete raw file separate from prose and a repeated unfinished fence', () => {
		const trailing = 'Here is the file.\n\n' + fence + 'html\n<!doctype html><html><body>Draft';
		const document = unfencedHtmlDocument(reasoning + '\n' + html + trailing)!;
		expect(document).toEqual({ prefix: reasoning + '\n', code: html, complete: true, suffix: trailing });
		const tokens = appendUnfencedHtmlDocuments(lexChatMarkdown(document.prefix), [document], lexChatMarkdown(document.suffix));
		expect(tokens.map(t => t.type)).toEqual(['details', 'code', 'paragraph', 'space', 'code']);
		expect(tokens[1]).toMatchObject({ text: html, complete: true });
		expect(tokens.at(-1)).toMatchObject({ text: '<!doctype html><html><body>Draft' });
		expect(unfencedHtmlDocument(html + trailing + ' 2', html)?.suffix).toBe(trailing + ' 2');
	});

	it('recovers any sequence of adjacent raw files, including an interrupted last one', () => {
		const draft = opening + '\n<body><script>const grid = [';
		const closed = '<!doctype html><html><body>Other</body></html>';
		const source = reasoning + '\n' + html + closed + '\n' + draft;
		const state = leadingUnfencedHtmlDocuments(source);
		expect(state).toEqual({
			prefix: reasoning + '\n', suffix: '',
			documents: [{ code: html, complete: true }, { code: closed, complete: true }, { code: draft, complete: false }]
		});
		expect(leadingUnfencedHtmlDocuments(source, [html, closed])).toEqual(state);
		expect(appendUnfencedHtmlDocuments(lexChatMarkdown(state.prefix), state.documents).map(token => token.type))
			.toEqual(['details', 'code', 'code', 'code']);
		const prose = '\n\nAn explanation with <html> in it.';
		expect(leadingUnfencedHtmlDocuments(html + prose)).toMatchObject({ suffix: prose, documents: [{ code: html }] });
	});

	it.each(['<script>const tag = "</html>";</script>', '<!-- </html> -->', '<textarea></html></textarea>'])(
		'ignores a quoted closing tag inside %s',
		body => {
			const raw = '<!doctype html><html><body>' + body;
			expect(unfencedHtmlDocument(raw)?.complete).toBe(false);
			expect(unfencedHtmlDocument(raw + '</body></html>Note')).toMatchObject({ complete: true, suffix: 'Note' });
		}
	);

	it.each([
		fence + 'html\n' + html + '\n' + fence,
		reasoning + '\n' + fence + 'html\n' + html,
		'~~~html\n' + html + '\n~~~',
		'Here is an example:\n\n' + html,
		'> ' + html,
		'<div>Use <html> as the root.</div>',
		'<video src="local.mp4"></video>',
		'<iframe src="/example"></iframe>',
		'<details type="reasoning">\n' + html
	])('does not reinterpret unrelated or already fenced Markdown: %.42s', source => {
		expect(unfencedHtmlDocument(source)).toBeNull();
	});
});
