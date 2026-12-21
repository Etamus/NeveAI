import type { Tokens, TokensList } from 'marked';
import { htmlLanguage } from '@codemirror/lang-html';
import { findMatchingClosingTag } from './extension';

const documentOpening = /^(?:<!doctype\s+html\s*>\s*)?<html(?:\s[^<>]*)?>/i;
const structuredDetails = /^<details\s+type="(?:reasoning|tool_calls|code_interpreter)"[^>]*>\r?\n/;

export function htmlDocumentEnd(code: string) {
	if (!/<\/html\s*>/i.test(code)) return 0;
	const root = htmlLanguage.parser.parse(code).topNode.getChild('Element');
	const close = root?.lastChild;
	return close?.name === 'CloseTag' && /^<\/html\s*>$/i.test(code.slice(close.from, close.to))
		? close.to : 0;
}

export function unfencedHtmlDocument(source: string, knownDocument = '') {
	if (!/<html[\s>]/i.test(source)) return null;
	let code = source.trimStart();
	while (structuredDetails.test(code)) {
		const end = findMatchingClosingTag(code, '<details', '</details>');
		if (end === -1) return null;
		code = code.slice(end).trimStart();
	}
	const opening = documentOpening.exec(code);
	if (!opening) return null;

	// An explicit document boundary is enough even if the model stops mid-file.
	// Do not convert HTML examples embedded in an otherwise normal Markdown answer.
	const end = knownDocument && code.startsWith(knownDocument) ? knownDocument.length : htmlDocumentEnd(code);
	if (!end && !/^<!doctype/i.test(code) && !/^\s*<(?:head|body)[\s>]/i.test(code.slice(opening[0].length))) return null;

	return {
		prefix: source.slice(0, source.length - code.length),
		code: end ? code.slice(0, end) : code,
		suffix: end ? code.slice(end) : '',
		complete: end > 0
	};
}

export function leadingUnfencedHtmlDocuments(source: string, knownDocuments: string[] = []) {
	const documents: { code: string; complete: boolean }[] = [];
	let prefix = '';
	let suffix = source;
	for (;;) {
		const page = unfencedHtmlDocument(suffix, knownDocuments[documents.length]);
		if (!page || (documents.length && page.prefix.trim())) break;
		if (!documents.length) prefix = page.prefix;
		documents.push({ code: page.code, complete: page.complete });
		suffix = page.suffix;
		if (!suffix) break;
	}
	return { documents, prefix, suffix };
}

export function appendUnfencedHtmlDocuments(
	tokens: TokensList,
	documents: { code: string; complete: boolean }[],
	suffix?: TokensList
): TokensList {
	// Keep the original source for copy/download. Synthetic fences can collide
	// with template literals, and normal Markdown substitutions can change code.
	const blocks = documents.map(({ code, complete }): Tokens.Code & { unfencedHtml: true; complete: boolean } => ({
		type: 'code', lang: 'html', raw: code, text: code, unfencedHtml: true, complete
	}));
	// A raw HTML answer can end with a Markdown closer without an opener.
	// Only suppress that single marker, never a second file or an explanation.
	const orphan = documents.at(-1)?.complete && suffix?.some(t => t.type === 'code') &&
		suffix.every(t => t.type === 'space' || (t.type === 'code' && !t.text && /^(?:`{3,}|~{3,})$/.test(t.raw.trim())));
	return Object.assign([...tokens, ...blocks, ...(orphan ? [] : suffix ?? [])], { links: suffix?.links ?? tokens.links });
}
