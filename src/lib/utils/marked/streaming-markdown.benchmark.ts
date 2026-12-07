// From the repo root: node node_modules/vite-node/vite-node.mjs --root src/lib/utils/marked src/lib/utils/marked/streaming-markdown.benchmark.ts
import { deepStrictEqual } from 'node:assert';
import { createChatMarkdownParser, lexChatMarkdown } from './chat-lexer';
import { prepareStreamingMarkdown, stabilizeStreamingBlocks } from './streaming-display';

const prose = Array.from({ length: 512 }, (_, i) =>
	(`Paragraph ${i} explains **one detail** about the result. ` +
		'The remaining text supplies context for the next step. ').padEnd(126, '.') + '\n\n'
).join('');

function grow(source: string, step: number) {
	const snapshots: string[] = [];
	for (let i = step; i < source.length; i += step) snapshots.push(source.slice(0, i));
	return [...snapshots, source];
}

const reference = '[See the result][ref].\n\n' + prose.slice(0, 8192);
const mixed = ('An **observation** and `code`.\n\n> quoted\n> text\n\n' +
	'| A | B |\n| - | - |\n| 1 | 2 |\n\n```ts\nexample();\n```\n\n').repeat(128);
const scenarios = {
	'64 KiB + small appends': Array.from({ length: 33 }, (_, i) => prose + 'Tail' + ' grows'.repeat(i)),
	'growing to 64 KiB': grow(prose, 1021),
	'mixed blocks': grow(mixed, 383),
	'one paragraph': grow('one long paragraph '.repeat(2048), 1021),
	'open fence': grow('```txt\n' + prose, 1021),
	'definition from the start': grow('[ref]: /path\n\n' + prose, 1021),
	'late definition + edits': [
		...grow(reference, 383), reference + '[ref]: /one', reference + '[ref]: /two',
		'Edited\n\n' + reference, reference.slice(0, 500), reference
	]
};

function run(snapshots: string[], streaming: boolean, countInput = false) {
	let chars = 0;
	const parse = countInput
		? createChatMarkdownParser((source) => {
			chars += source.length;
			return lexChatMarkdown(source);
		})
		: createChatMarkdownParser();
	let parseMs = 0;
	const start = performance.now();
	for (const source of snapshots) {
		const prepared = prepareStreamingMarkdown(source);
		const t = performance.now();
		const tokens = parse(prepared, streaming);
		parseMs += performance.now() - t;
		const visible = stabilizeStreamingBlocks(tokens, source);
		if (countInput && streaming) {
			const expected = lexChatMarkdown(prepared);
			deepStrictEqual(tokens, expected);
			deepStrictEqual(visible, stabilizeStreamingBlocks(expected, source));
		}
	}
	const liveMs = performance.now() - start;
	const liveChars = chars;
	const final = snapshots[snapshots.length - 1];
	const end = performance.now();
	const finished = parse(final, false);
	const finishMs = performance.now() - end;
	deepStrictEqual(finished, lexChatMarkdown(final));
	return { parseMs, liveMs, liveChars, finishMs };
}

console.log(`Node ${process.version}; median of 3 runs after warmup. Live columns exclude finish.`);
const rows = [];
for (const [shape, snapshots] of Object.entries(scenarios)) {
	for (const streaming of [false, true]) {
		// Count work during warmup; time the uninstrumented production parser.
		const { liveChars } = run(snapshots, streaming, true);
		const runs = Array.from({ length: 3 }, () => run(snapshots, streaming));
		const median = (key: keyof typeof runs[number]) => runs.map(r => r[key]).sort((a, b) => a - b)[1];
		rows.push({
			shape, mode: streaming ? 'stream' : 'full', updates: snapshots.length,
			'lexed KiB': +(liveChars / 1024).toFixed(1),
			'parse ms/update': +(median('parseMs') / snapshots.length).toFixed(2),
			'prepare+parse+stabilize ms': +median('liveMs').toFixed(1),
			'finish ms': +median('finishMs').toFixed(2)
		});
	}
}
console.table(rows);
