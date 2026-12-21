import { Marked } from 'marked';
import { htmlLanguage } from '@codemirror/lang-html';
import { decode } from 'html-entities';
import { removeDetails } from '$lib/utils';
import { isWithinCodeBlock } from 'remend';
import { normalizeArtifactPath } from './path';
import { htmlDocumentEnd, leadingUnfencedHtmlDocuments } from '../marked/unfenced-html';
import { isExecutableArtifactScript } from './scriptTypes';
export { normalizeArtifactPath } from './path';

export type ArtifactFile = { path: string; language: string; content: string; explicitDependencies?: true };
const lexer = new Marked();
const aliases: Record<string, string> = {
	javascript: 'js',
	typescript: 'ts',
	react: 'jsx',
	htm: 'html'
};
const supported = new Set(['html', 'css', 'js', 'jsx', 'ts', 'tsx', 'json']);
function startsDocument(text: string) {
	let head = text.trimStart();
	while (head.startsWith('<!--')) {
		const end = head.indexOf('-->', 4);
		if (end === -1) return false;
		head = head.slice(end + 3).trimStart();
	}
	return /^(?:<!doctype\s+html\b|<html(?:\s|>))/i.test(head);
}

function linkedArtifactPaths(page: ArtifactFile): Set<string> {
	const source = page.content;
	const directory = page.path.slice(0, page.path.lastIndexOf('/') + 1);
	const paths = new Set<string>();
	htmlLanguage.parser.parse(source).iterate({
		enter({ name, node }) {
			if (name !== 'OpenTag' && name !== 'SelfClosingTag') return;
			const tag = node.getChild('TagName');
			const kind = tag && source.slice(tag.from, tag.to).toLowerCase();
			if (kind !== 'link' && kind !== 'script') return;
			const attrs = new Map<string, string>();
			for (const attr of node.getChildren('Attribute')) {
				const key = attr.getChild('AttributeName');
				const value = attr.getChild('AttributeValue') ?? attr.getChild('UnquotedAttributeValue');
				if (key && value) attrs.set(source.slice(key.from, key.to).toLowerCase(),
					decode(source.slice(value.from, value.to).replace(/^(['"])([\s\S]*)\1$/, '$2'), { scope: 'attribute' }));
			}
			const url = (kind === 'link' && attrs.get('rel')?.toLowerCase() === 'stylesheet' ? attrs.get('href')
				: kind === 'script' && isExecutableArtifactScript(attrs.get('type')) ? attrs.get('src') : '')?.trim();
			if (!url || /^(?:[a-z][\w+.-]*:|\/\/|[?#])/i.test(url)) return;
			try {
				paths.add(normalizeArtifactPath((url.startsWith('/') ? url : directory + url).replace(/[?#].*$/, '')));
			} catch { /* Not a path within the artifact. */ }
		}
	});
	return paths;
}

export function visibleArtifactSource(content: string): string {
	const visible = removeDetails(content, ['reasoning', 'code_interpreter', 'tool_calls']);
	for (const match of visible.matchAll(
		/<details\b[^>]*\btype=["'](?:reasoning|code_interpreter|tool_calls)["'][^>]*>/gi
	)) {
		if (!isWithinCodeBlock(visible, match.index!)) return visible.slice(0, match.index);
	}
	return visible;
}

export function artifactFiles(content: string, unfinished = false): ArtifactFile[] {
	const files: ArtifactFile[] = [];
	const visible = visibleArtifactSource(content);
	const hasFence = /^ {0,3}(?:`{3,}|~{3,})/m.test(visible);
	const hasAdjacentDocuments = /<\/html\s*>\s*(?:<!doctype\s+html\s*>\s*)?<html[\s>]/i.test(visible);
	const raw = hasFence || hasAdjacentDocuments ? leadingUnfencedHtmlDocuments(visible) : null;
	const complete = raw?.documents.findLast(document => document.complete);
	const standalone = raw && complete && (raw.documents.length > 1 || /^ {0,3}(?:`{3,}|~{3,})/m.test(raw.suffix));
	const unnamed = new Map<string, ArtifactFile | null>();
	if (standalone) {
		files.push({ path: 'index.html', language: 'html', content: complete.code, explicitDependencies: true });
	}
	let preceding = '';
	for (const token of lexer.lexer(standalone ? raw.suffix : visible)) {
		if (token.type !== 'code') {
			if (token.type !== 'space') preceding = token.raw;
			continue;
		}
		const fence = token.raw.match(/^ {0,3}(`{3,}|~{3,})/);
		if (!fence) continue;
		const closed = new RegExp(`\\n {0,3}${fence[1][0]}{${fence[1].length},}[ \\t]*(?:\\r?\\n)?$`).test(token.raw);
		if (!closed && (!unfinished || standalone)) continue;
		const info = token.lang ?? '';
		const first = info.split(/\s+/)[0].toLowerCase();
		let language = aliases[first] ?? first;
		const named =
			info.match(/(?:[\w@./-]+\.(?:html?|css|[cm]?js|jsx|tsx?|json))\b/i)?.[0] ??
			preceding.match(/(?:^|[\s`])([\w@./-]+\.(?:html?|css|[cm]?js|jsx|tsx?|json))[`\s:]*$/i)?.[1];
		if (named && !supported.has(language))
			language = aliases[named.split('.').at(-1)!] ?? named.split('.').at(-1)!;
		if (!supported.has(language)) continue;
		let path: string;
		try {
			path = named
				? normalizeArtifactPath(named)
				: language === 'html'
					? 'index.html'
					: language === 'css'
						? 'styles.css'
						: ['jsx', 'tsx'].includes(language)
							? `App.${language}`
							: `main.${language}`;
		} catch {
			continue;
		}
		const existing = files.find((file) => file.path === path);
		if (standalone) {
			// Fences following a whole document are not fragments of that document.
			// Keep named files available to explicit links/imports, not auto-injected.
			if (language === 'html') {
				if (startsDocument(token.text) && htmlDocumentEnd(token.text) > 0) {
					if (existing) existing.content = token.text;
					else files.push({ path, language, content: token.text, explicitDependencies: true });
				}
			} else if (named && !existing) files.push({ path, language, content: token.text });
			else if (!named && !existing) unnamed.set(path, unnamed.has(path) ? null : { path, language, content: token.text });
			preceding = '';
			continue;
		}
		// Two standalone documents at the same path are revisions, not fragments.
		// Keep the previous preview while a replacement fence is still streaming.
		if (existing && language === 'html' && startsDocument(existing.content) && startsDocument(token.text)) {
			if (closed) existing.content = token.text;
		} else if (existing) existing.content += '\n' + token.text;
		else files.push({ path, language, content: token.text });
		preceding = '';
	}
	if ([...unnamed.values()].some(Boolean)) {
		const linked = new Set(files.filter(file => file.language === 'html').flatMap(file => [...linkedArtifactPaths(file)]));
		for (const [path, file] of unnamed) {
			if (file && linked.has(path) && !files.some(entry => entry.path === path)) files.push(file);
		}
	}
	return files;
}

export const isReactFile = (file: ArtifactFile) =>
	['jsx', 'tsx'].includes(file.language) ||
	(['js', 'ts'].includes(file.language) &&
		/(?:from\s*['"]react(?:\/|['"])|React\.(?:createElement|useState)|(?:return|=>)\s*\(?\s*<[A-Za-z])/.test(
			file.content
		));

export function artifactEntry(files: ArtifactFile[]): ArtifactFile | undefined {
	return (
		files.find((file) => file.path === 'index.html') ??
		files.find((file) => file.language === 'html') ??
		files.find((file) => /(?:^|\/)(?:main|index)\.[jt]sx?$/.test(file.path) && isReactFile(file)) ??
		files.find((file) => /(?:^|\/)App\.[jt]sx?$/.test(file.path)) ??
		files.find(isReactFile) ??
		files.find(
			(file) => ['js', 'ts'].includes(file.language) && /\bdocument\s*[.[]/.test(file.content)
		)
	);
}
