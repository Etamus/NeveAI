import { marked } from 'marked';

const downloadPath = /^\/api\/v1\/files\/([\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12})\/content$/i;
export type ProjectOutputPart = { text: string; fileId?: string; previewId?: string };

// The worker returns prose, diagnostics and same-origin download links, never executable markup.
export function projectAgentOutput(content: string) {
	const parts: ProjectOutputPart[] = [];
	let archive: { id: string; name: string; url: string; generated: true; type: string; content_type: string } | undefined;
	for (const block of marked.lexer(content)) {
		if (block.type === 'paragraph') {
			for (const token of block.tokens) {
				const id = (token.type === 'link' || token.type === 'image') && downloadPath.exec(token.href)?.[1];
				if (id && token.type === 'link' && token.text.toLowerCase() === 'project.zip') {
					archive = { id, name: 'project.zip', url: token.href, generated: true, type: 'file', content_type: 'application/zip' };
				} else if (id && token.type === 'link') parts.push({ text: token.text, fileId: id });
				else if (id && token.type === 'image') parts.push({ text: token.text, previewId: id });
				else if (token.type === 'text' && block.tokens.length === 1) parts.push({ text: token.raw.replace(/^[ \t]*project\.zip[ \t]*(?:\n|$)/gim, '') });
				else parts.push({ text: token.raw });
			}
			parts.push({ text: block.raw.slice(block.text.length) });
		} else {
			parts.push({ text: block.raw });
		}
	}
	while (parts.length && !parts.at(-1)!.text.trim() && !parts.at(-1)!.previewId) parts.pop();
	return { parts, archive };
}
