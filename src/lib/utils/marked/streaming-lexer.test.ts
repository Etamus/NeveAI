import { describe, expect, it, vi } from 'vitest';
import { createChatMarkdownParser, lexChatMarkdown } from './chat-lexer';
import { prepareStreamingMarkdown, stabilizeStreamingBlocks } from './streaming-display';

const intro = 'First **paragraph**.\n\nSecond paragraph.\n\n';
const details = '<details type="reasoning">\n<summary>Thinking</summary>\nBody\n</details>';

describe('streaming chat lexer', () => {
	it.each(Object.entries({
		'tables and setext': 'Title\n---\n\n| A | B | C |\n| --- | --- --- |\n| 1 | 2 | 3 |\n\nNext',
		'quoted table and lazy quote': '> | A | B |\n> | - | - |\n> | 1 | 2 |\n>\n> > Quote\nlazy text\n\nNext',
		'loose list and indented continuations': '- one\n\n  continued\n\n- two\n  - inner\n\nNext',
		'fences and false closers': '````js\ncode\n\n```\n\nStill code\n````\n\nNext\n\n~~~md\n# text',
		'structured boundary and literal tags': '1. Result.\n' + details + '\n\nNext\n\n~~~html\n' + details + '\n~~~',
		'nested details': '<details>\nA\n\nB\n' + details + '\n</details>\n\nNext',
		'forward and multiline definitions': '[**site**][key]\n\nA [key].\n\n[key]:\n /url\n "title"\n\nNext',
		'definition label crossing blank lines': '[label\n\nMore\n\nlines]: /path\n\nNext',
		'inline HTML state': 'Open <a href="/">link\n\nVisit www.example.org</a>\n\nAn <code>\n\nA & B</code>',
		'HTML block crossing blank lines': '<!-- open\n\nNot a paragraph.\n\n-->\n\nNext',
		'display math across blocks': 'Before\n\n$$\nA\n\nB\n$$\n\nAfter\n\n\\[C\n\nD\\]',
		'repaired inline tail': 'A **bold** *tail*, `inline`, ~~del~~, [label](https://example.org) and [^note].',
		'line ending normalization': 'Text\r\n\r\n\tcode\r\n\r\nNext\r\rTitle\r---',
		'pending rule or list': '---\n\nText\n\n*   **Table:**\n\nNext'
	}))('matches full lex and visible output at every prefix: %s', (_, body) => {
		const parseRaw = createChatMarkdownParser();
		const parseDisplay = createChatMarkdownParser();
		for (let n = 0; n <= body.length; n++) {
			const raw = intro + body.slice(0, n);
			const expected = lexChatMarkdown(raw);
			const actual = parseRaw(raw, true);
			expect(actual, raw).toEqual(expected);
			expect(actual.links).toEqual(expected.links);
			const prepared = prepareStreamingMarkdown(raw);
			expect(stabilizeStreamingBlocks(parseDisplay(prepared, true), raw), raw).toEqual(
				stabilizeStreamingBlocks(lexChatMarkdown(prepared), raw)
			);
		}
		expect(parseDisplay(intro + body)).toEqual(lexChatMarkdown(intro + body));
	});

	it('keeps prefix identities across tail repairs, checks the anchor on edits, and fully lexes on finish', () => {
		const lexer = vi.fn(lexChatMarkdown);
		const parse = createChatMarkdownParser(lexer);
		const first = parse(intro + 'Tail **open**', true);
		const extended = parse(intro + 'Tail **opening**', true);
		expect(lexer).toHaveBeenLastCalledWith('Tail **opening**');
		expect(extended[0]).toBe(first[0]);
		expect(extended.at(-1)).not.toBe(first.at(-1));
		expect(first).toEqual(lexChatMarkdown(intro + 'Tail **open**'));

		const edited = intro.replace('First', 'Edited') + 'Tail';
		expect(parse(edited, true)).toEqual(lexChatMarkdown(edited));
		expect(lexer).toHaveBeenLastCalledWith(edited);
		const live = parse(edited + '!', true);
		expect(lexer).toHaveBeenLastCalledWith('Tail!');
		expect(parse(edited + '!', true)).toBe(live);
		lexer.mockClear();
		const done = parse(edited + '!');
		expect(lexer.mock.calls).toEqual([[edited + '!']]);
		expect(done).toEqual(lexChatMarkdown(edited + '!'));
		expect(done[0]).toBe(live[0]);
		expect(parse(edited + '!')).toBe(done);
		expect(lexer).toHaveBeenCalledTimes(1);
		for (const source of [edited.slice(0, 6), '', intro + 'Replayed']) {
			expect(parse(source, true)).toEqual(lexChatMarkdown(source));
			expect(lexer).toHaveBeenLastCalledWith(source);
		}
	});

	it('invalidates the prefix and link map for late, nested, duplicate, edited and removed definitions', () => {
		const lexer = vi.fn(lexChatMarkdown);
		const parse = createChatMarkdownParser(lexer);
		const base = 'Read [the **site**][ref].\n\nAnother [ref].\n\nTail';
		const before = parse(base, true);
		parse(base + '.', true);
		expect(lexer).toHaveBeenLastCalledWith('Tail.');
		for (const suffix of ['> [ref]: /quoted', '- [ref]: /listed', '[ref]: /one\n "a title"\n\n[ref]: /two', '[ref]: /edited']) {
			const source = base + '\n\n' + suffix;
			const actual = parse(source, true);
			const expected = lexChatMarkdown(source);
			expect(lexer).toHaveBeenLastCalledWith(source);
			expect(expected.links.ref).toBeDefined();
			expect(actual.links).toEqual(expected.links);
			expect(actual).toEqual(expected);
			expect(actual[0]).not.toBe(before[0]);
		}
		expect(parse(base, true)).toEqual(before);
		expect(parse(base, true).links).toEqual(before.links);
	});

	it('does not freeze an apparent blank-line boundary inside a list, fence, math, HTML or normalized source', () => {
		const parse = createChatMarkdownParser();
		for (const [before, after] of [
			['- first\n\nLater', '- first\n\n  Later (now a continuation)'],
			['- first\n\nLater', '- first\n\n- Later (now a loose item)'],
			['~~~md\n\nText\n\nMore', '~~~md\n\nText\n\nMore\n~~~'],
			['\\begin{equation}\nx\n\nMath', '\\begin{equation}\nx\n\nMath\\end{equation}'],
			['A <kbd> key\n\nB', 'A <kbd> key\n\nB & C</kbd>'],
			['<details>\n\nA\n\nB', '<details>\n\nA\n\nB</details>'],
			['\tA\n\nNext', '\tA\n\nNext **bold**'],
			['Title\r\n\r\nNext', 'Title\r\n\r\nNext\r\n---']
		]) {
			for (const source of [intro + before, intro + after]) {
				expect(parse(source, true)).toEqual(lexChatMarkdown(source));
			}
		}
	});

	it('rechecks earlier paragraph clipping when a distant display-math closer arrives', () => {
		const parse = createChatMarkdownParser();
		const base = 'Intro\nA|B\n|-|\n\nWitness';
		const before = parse(base, true);
		expect(before[0].raw).toBe('Intro\n');
		for (const [opener, closer] of [['$$', '$$'], ['\\[', '\\]'], ['\\begin{equation}', '\\end{equation}']]) {
			parse(base + '\n\n' + opener + 'x', true);
			const source = base + '\n\n' + opener + 'x' + closer;
			const after = parse(source, true);
			expect(after[0].raw).toContain('Intro\n\nA|B');
			expect(after).toEqual(lexChatMarkdown(source));
		}
	});

	it('can resume after closed opaque blocks without normalizing structured tags out of fence context', () => {
		const lexer = vi.fn(lexChatMarkdown);
		const parse = createChatMarkdownParser(lexer);
		const prefix = '1. Last item.\n' + details + '\n\n' +
			'```html\n' + details + '\n\nStill literal.\n```\n\n';
		const before = parse(prefix + 'Answer', true);
		const next = parse(prefix + 'Answer grows', true);
		expect(lexer).toHaveBeenLastCalledWith('Answer grows');
		expect(next[0]).toBe(before[0]);
		expect(next).toEqual(lexChatMarkdown(prefix + 'Answer grows'));
	});

	it('removes temporary inline repairs and restores held blocks at finish', () => {
		for (const tail of ['An **unfinished span', '---', '```py', '| Header', '$$\nx']) {
			const parse = createChatMarkdownParser();
			const source = intro + tail;
			const live = stabilizeStreamingBlocks(parse(prepareStreamingMarkdown(source), true), source);
			const finished = parse(source);
			expect(live).not.toEqual(finished);
			expect(finished).toEqual(lexChatMarkdown(source));
		}
	});

	it('matches full parses across seeded combinations, including rewinds and tail replacements', () => {
		let seed = 0x2048;
		const sample = (n: number) => {
			seed = (Math.imul(1664525, seed) + 1013904223) >>> 0;
			return Math.floor(seed / 0x100000000 * n);
		};
		const lines = [
			'A [ref]', 'Title', '---', '| A | B |', '| - | - |', '| - - |', '> quote', '>',
			'- one', '1. two', '  - inner', '    indent', '~~~', '````js', '```', '# heading',
			'[partial', 'a **span**', '\tcontinued', 'raw <code>', '</code>'
		];
		const gaps = ['\n', '\n\n', '\n\n', '\n \n', '\r\n'];
		for (let run = 0; run < 64; run++) {
			const parse = createChatMarkdownParser();
			let source = intro + 'Answer';
			for (let i = 0; i < 24; i++) {
				if (i % 7 === 6) source = source.slice(0, sample(source.length));
				source += gaps[sample(gaps.length)] + lines[sample(lines.length)];
				if (i === 20) source += ['\n\n[ref]: /late', '\n\n$$x$$', '\n' + details][run % 3];
				const actual = parse(source, true);
				const expected = lexChatMarkdown(source);
				expect(actual, source).toEqual(expected);
				expect(actual.links).toEqual(expected.links);
			}
		}
	});

	it('lexes less than two document lengths while growing 512 paragraphs to 64 KiB', () => {
		const source = ('A **paragraph** with some text.'.padEnd(126, '.') + '\n\n').repeat(512);
		let chars = 0;
		const parse = createChatMarkdownParser((input) => {
			chars += input.length;
			return lexChatMarkdown(input);
		});
		for (let end = 383; end < source.length; end += 383) parse(source.slice(0, end), true);
		expect(parse(source, true)).toEqual(lexChatMarkdown(source));
		expect(chars).toBeLessThan(2 * source.length);
		const beforeFinish = chars;
		expect(parse(source)).toEqual(lexChatMarkdown(source));
		expect(chars - beforeFinish).toBe(source.length);
	});

	it('uses a single full lex per changed snapshot when no restart is possible', () => {
		const lexer = vi.fn(lexChatMarkdown);
		const parse = createChatMarkdownParser(lexer);
		for (const source of [
			'word '.repeat(4096), 'word '.repeat(4096) + 'x',
			'```\n' + intro.repeat(512), '```\n' + intro.repeat(512) + '\nend',
			'[ref]: /path\n\n' + intro.repeat(64)
		]) {
			lexer.mockClear();
			expect(parse(source, true)).toEqual(lexChatMarkdown(source));
			expect(lexer.mock.calls).toEqual([[source]]);
		}
	});
});
