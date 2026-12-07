import { Marked, marked, Tokenizer, type MarkedExtension, type TokensList } from 'marked';
import detailsExtension from './extension';
import katexExtension from './katex-extension';
import citationExtension from './citation-extension';
import footnoteExtension from './footnote-extension';
import { disableSingleTilde } from './strikethrough-extension';
import { isWithinCodeBlock } from 'remend';
import { mentionExtension } from './mention-extension';

const tolerantTable: MarkedExtension = {
	tokenizer: {
		table(source) {
			const match = /^([^\n]*\|[^\n]*)\n( {0,3}\|?[:\- |\t]+)(?=\r?(?:\n|$))/.exec(source);
			if (!match || !/[:\-][ \t]+:?-/.test(match[2])) return false;
			const separator = match[2].replace(/(:?-+:?)[ \t]+(?=:?-+:?)/g, '$1 | ');
			if (separator === match[2]) return false;
			const prefix = `${match[1]}\n${separator}`;
			// The normal GFM tokenizer validates column count and cell syntax. Running
			// here also leaves fenced/indented code and literal HTML blocks untouched.
			const table = Tokenizer.prototype.table.call(this, prefix + source.slice(match[0].length));
			if (!table || !table.raw.startsWith(prefix)) return false;
			// The lexer consumes the original source, not the repaired string.
			table.raw = match[0] + table.raw.slice(prefix.length);
			return table;
		}
	}
};

function extensions(): MarkedExtension[] {
	const options = { throwOnError: false, breaks: true };
	return [
		katexExtension(options),
		detailsExtension(options),
		citationExtension(),
		footnoteExtension(),
		tolerantTable,
		disableSingleTilde,
		{ extensions: ['@', '#', '$'].map((triggerChar) => mentionExtension({ triggerChar })) }
	] as MarkedExtension[];
}

// Nested details/alert renderers still use global marked. Configure compatibility
// once per module, never once per mounted message.
marked.use(...extensions());

// Other consumers can mutate global marked without affecting the main lexer.
const chatMarked = new Marked(...extensions());

function separateStructuredBlocks(source: string): string {
	// Structured output is a separate block, not a lazy continuation of a list.
	// Keep literal examples inside code untouched, including unfinished fences.
	return source.replace(/^<details\s+type="(?:reasoning|tool_calls|code_interpreter)"[^>]*>\r?\n/gm,
		(tag, offset) => offset > 0 && !source.endsWith('\n\n', offset) &&
			!isWithinCodeBlock(source, offset) ? '\n' + tag : tag);
}

const lexBlocks = (source: string): TokensList => chatMarked.lexer(source);
export const lexChatMarkdown = (source: string): TokensList => lexBlocks(separateStructuredBlocks(source));

function equalToken(a: unknown, b: unknown): boolean {
	if (a === b) return true;
	if (!a || !b || typeof a !== 'object' || typeof b !== 'object') return false;
	if (Array.isArray(a) !== Array.isArray(b)) return false;
	const keys = Object.keys(a);
	const left = a as Record<string, unknown>;
	const right = b as Record<string, unknown>;
	return (
		keys.length === Object.keys(b).length &&
		keys.every(
			(key) => Object.prototype.hasOwnProperty.call(b, key) && equalToken(left[key], right[key])
		)
	);
}

// Definitions can change earlier inline tokens. Display math can close across
// blocks, and its start hook changes where Marked clips earlier paragraphs.
const documentWideSyntax = /\]:|\$\$|\\\[|\\begin\{equation\}/;
const unindentedLetter = /\p{L}/u;
type Checkpoint = { count: number; end: number; anchor: string };

function advanceCheckpoint(source: string, tail: TokensList, prior?: Checkpoint): Checkpoint | undefined {
	let offset = prior?.end ?? 0;
	let end = offset;
	let count = 0;
	for (let i = 0; i + 1 < tail.length; i++) {
		const { type, raw } = tail[i];
		// Don't translate Marked's CRLF/tab normalization or synthesized raw
		// back to source offsets. Inline HTML can carry link/raw state across
		// blocks; only code and completed details have opaque bodies.
		if (!source.startsWith(raw, offset)) break;
		if (raw.includes('<') && type !== 'code' && type !== 'details') break;
		offset += raw.length;
		// A blank line *inside* a token isn't a boundary. Even between tokens
		// a loose list could resume with indentation or a new bullet. Keep a
		// witness character from the following unindented line in the anchor.
		if (source.endsWith('\n\n', offset) && unindentedLetter.test(source.charAt(offset))) {
			end = offset;
			count = i + 1;
		}
	}
	return count
		? { count: (prior?.count ?? 0) + count, end, anchor: source.slice(0, end + 1) }
		: prior;
}

export function createChatMarkdownParser(lexer = lexBlocks) {
	let previousSource: string | undefined;
	let previous: TokensList | undefined;
	let wasStreaming = false;
	let checkpoint: Checkpoint | undefined;
	return (source: string, streaming = false): TokensList => {
		// A live-to-finished transition must run the canonical lexer even if the
		// final text is byte-for-byte identical to the last prepared snapshot.
		if (source === previousSource && previous && streaming === wasStreaming) return previous;
		// This normalization needs the original fence context, even for a tail lex.
		const markdown = separateStructuredBlocks(source);
		const canCheckpoint = streaming && !documentWideSyntax.test(markdown);
		if (checkpoint && (!canCheckpoint || !markdown.startsWith(checkpoint.anchor))) checkpoint = undefined;
		const keep = checkpoint?.count ?? 0;
		const tail = lexer(markdown.slice(checkpoint?.end ?? 0));
		// Raw equality alone misses forward definitions changing nested inline tokens.
		if (previous) {
			for (let i = 0; i < tail.length; i++) {
				if (equalToken(previous[keep + i], tail[i])) tail[i] = previous[keep + i];
			}
		}
		let next = tail;
		if (keep && previous) {
			next = previous.slice(0, keep) as TokensList;
			for (const token of tail) next.push(token);
			next.links = tail.links;
		}
		if (canCheckpoint) checkpoint = advanceCheckpoint(markdown, tail, checkpoint);
		previousSource = source;
		previous = next;
		wasStreaming = streaming;
		return next;
	};
}
