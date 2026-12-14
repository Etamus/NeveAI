import { getCodeBlockContents, createMessagesList } from '$lib/utils';
import { isProjectAgentTurn, ownedArtifactEdit } from './chatIntegration';
import { explicitEditFilename, maxEditFileBytes, previewEditTarget, type ArtifactEditTarget } from './artifactEditRequest';
import { artifactFiles, artifactEntry, normalizeArtifactPath, visibleArtifactSource, type ArtifactFile } from './artifacts/project';

export type ArtifactResult = {
	id: string;
	type: 'iframe' | 'svg';
	content: string;
	filename: string;
	rawHtml?: string;
	rawCss?: string;
	rawJs?: string;
	files?: ArtifactFile[];
	entry?: string;
	live?: boolean;
	projectDownloadName?: string;
	generatedFile?: { message_id: string; id: string; path?: string; mime?: string; displayName?: string };
};

export const artifactOwnerId = (item: ArtifactResult) =>
	item.generatedFile?.message_id ?? item.id.replace(/:(?:html|svg:\d+)$/, '');

export function ownsGeneratedPreview(message: any, item: ArtifactResult) {
	const file = item.generatedFile;
	return !!file && message?.id === file.message_id && message.files?.some((f: any) =>
		f.generated && f.source === 'artifact-edit' && f.id === file.id && f.name === item.filename);
}

// Follow only the recorded edit target. Never borrow a same-named file from another reply.
function revisionProject(history: any, reply: any, file: any, seen = new Set<string>()): {artifact: ArtifactResult; path: string} | undefined {
	const name = file.edit_source_name ?? file.name;
	const target = ownedArtifactEdit(history?.messages?.[reply.parentId]);
	if (!target || target.name !== name || seen.has(reply.id)) return;
	seen.add(reply.id);
	const owner = history.messages[target.message_id];
	if (owner?.role !== 'assistant') return;
	for (const artifact of messageArtifacts(history, owner)) {
		const matches = artifact.files?.filter(f => f.content === target.source &&
			(f.path.split('/').at(-1) === name || (f.path === 'index.html' && artifact.filename === name)));
		if (matches?.length === 1 && artifact.files!.length > 1) return {artifact, path:matches[0].path};
	}
	const previous = owner.files?.find(f => f.generated && f.source === 'artifact-edit' && f.name === name);
	if (previous) return revisionProject(history, owner, previous, seen);
}

const sourceTitle = (source: string) => source.match(/<title\b[^>]*>([^<]+)<\/title>/i)?.[1]?.trim();

const syntheticPreviewName = /^artifact(?:-\d+)?\.(?:html?|svg)$/i;

export function revisionDisplayName(history: any, reply: any, file: any): string | undefined {
	if (!file?.generated || file.source !== 'artifact-edit') return;
	if (typeof file.display_name === 'string' && file.display_name.trim()) return file.display_name.trim();
	if (!syntheticPreviewName.test(file.name)) return file.name;
	const parent = history?.messages?.[reply.parentId];
	const target = parent?.role === 'user' ? parent.artifact_edit : null;
	return target?.name === (file.edit_source_name ?? file.name) && typeof target.source === 'string'
		? sourceTitle(target.source) || file.name : file.name;
}

export function projectRevisionDownloadName(file: any): string | undefined {
	const project = file?.coding_project;
	if (file?.source !== 'artifact-edit' || project?.bundled !== true || !/\.html?$/i.test(project.entry ?? '')) return;
	try {
		const entry = normalizeArtifactPath(project.entry);
		return /\.html?$/i.test(file.name) ? file.name : entry.split('/').at(-1);
	} catch { return undefined; }
}

export function generatedPreviewPlan(history: any, reply: any, file: any) {
	if (!file?.generated || file.source !== 'artifact-edit' || !file.id || !file.name) return;
	const savedProject = file.coding_project;
	if (savedProject && Array.isArray(savedProject.siblings) && savedProject.siblings.length <= 64) {
		try {
			const entry = normalizeArtifactPath(savedProject.entry);
			const target = normalizeArtifactPath(savedProject.target);
			const files: ArtifactFile[] = savedProject.siblings.map(({path,content}: {path:string;content:string}) => {
				const normalized=normalizeArtifactPath(path);
				return {path:normalized, language:normalized.split('.').at(-1)!.replace(/^htm$/,'html'), content};
			});
			if (target === entry || files.some(part=>part.path===entry)) return (source: string): ArtifactResult => ({
				id:reply.id + ':file:' + file.id, type:'iframe', filename:file.name, entry,
				projectDownloadName:projectRevisionDownloadName(file),
				content:target === entry ? source : files.find(part=>part.path===entry)!.content,
				files:[...files,{path:target, language:target.split('.').at(-1)!.replace(/^htm$/,'html'),content:source}],
				generatedFile:{message_id:reply.id,id:file.id,path:target,mime:file.content_type,displayName:revisionDisplayName(history,reply,file)}
			});
		} catch { /* Malformed old file metadata cannot supply a preview. */ }
	}
	const project = revisionProject(history, reply, file);
	const svg = /\.svg$/i.test(file.name) || file.content_type === 'image/svg+xml';
	if (!project && !svg && !/\.html?$/i.test(file.name) && file.content_type?.split(';')[0] !== 'text/html') return;
	return (source: string): ArtifactResult => ({
		...(project ? {entry:project.artifact.entry, files:project.artifact.files!.map(f =>
			f.path === project.path ? {...f, content:source} : f)} : {}),
		content: project && !project.artifact.files!.some(f => f.path === project.path && f.path === project.artifact.entry && f.language === 'html')
			? project.artifact.content : source,
		id:reply.id + ':file:' + file.id, type:svg ? 'svg' : 'iframe', filename:file.name,
		generatedFile:{message_id:reply.id, id:file.id, path:project?.path, mime:file.content_type, displayName:revisionDisplayName(history, reply, file)}
	});
}

export function artifactDisplayName(item: ArtifactResult) {
	if (item.generatedFile) return item.generatedFile.displayName || item.filename;
	const source = item.files?.find(file => file.path === item.entry)?.content ?? item.content;
	const title = sourceTitle(source);
	return title || item.entry || item.filename;
}

export function savedArtifactChoices(history: any, loaded: ReadonlySet<string>) {
	const choices: { id: string; name: string; fileId: string; filename: string; read: (source: string) => ArtifactResult }[] = [];
	for (const reply of createMessagesList(history, history.currentId)) {
		if (reply.role !== 'assistant' || !reply.files?.length || isProjectAgentTurn(history.messages[reply.parentId], reply)) continue;
		for (const file of reply.files) {
			const id = reply.id + ':file:' + file.id;
			if (loaded.has(id)) continue;
			const read = generatedPreviewPlan(history, reply, file);
			if (read) choices.push({ id, name: revisionDisplayName(history, reply, file) ?? file.name, fileId: file.id, filename: file.name, read });
		}
	}
	return choices;
}

export const artifactFormat = (item: ArtifactResult) => item.type === 'svg' ? 'SVG' : 'HTML';

function incompleteCodingRecovery(reply: any) {
	return reply.statusHistory?.some((status: any) => status.action === 'artifact_edit' && (
		status.coding_phase === 'incomplete_recovery' ||
		// Older conversations only stored a localized description.
		status.description === 'A resposta n\u00e3o trouxe uma vers\u00e3o completa do arquivo para verificar.' ||
		status.description === 'The answer did not include a complete version of the file to verify.'
	));
}

export function latestCodingRevision(history: any, parentId: string | null) {
	if (!parentId) return null;
	const branch = createMessagesList(history, parentId);
	for (let i = branch.length - 1; i >= 0; i--) {
		const reply = branch[i];
		if (reply.role !== 'assistant' || reply.done === false || reply.error) continue;
		const saved = reply.files?.findLast((file: any) => file.generated && file.source === 'artifact-edit' &&
			typeof file.id === 'string' && explicitEditFilename(file.name) && !(file.size > maxEditFileBytes));
		if (saved) return {name:saved.name, file_id:saved.id, message_id:reply.id};
		if (incompleteCodingRecovery(reply)) continue;
		const item = messageArtifacts(history, reply).findLast(a => explicitEditFilename(previewEditTarget(a, reply.id).name));
		if (item) {
			const target = previewEditTarget(item, reply.id);
			if (new Blob([target.source]).size <= maxEditFileBytes) return {
				...target,
				...editPreviewContext(history, { parentId, artifact_edit_preview_id:item.id }, target)
			};
		}
		const code = getCodeBlockContents(String(reply.content || '')).codeBlocks.findLast(b =>
			/^(?:javascript|js|mjs|cjs|jsx|typescript|ts|tsx|css|svg)$/i.test(b.lang) && b.code.trim());
		if (code && new Blob([code.code]).size <= maxEditFileBytes) {
			const language = ({javascript:'js',typescript:'ts'} as Record<string,string>)[code.lang] ?? code.lang;
			return {name:'code.'+language, source:code.code, language, message_id:reply.id};
		}
	}
	return null;
}

// Rebuild the selected preview for this request only. History stores its ID, not its sibling files.
export function editPreviewContext(history: any, turn: any, target: ArtifactEditTarget) {
	const id = turn.artifact_edit_preview_id;
	if (typeof id !== 'string' || !id) return;
	const owner = history.messages?.[target.message_id];
	if (owner?.role !== 'assistant' || !createMessagesList(history, turn.parentId).some(m => m.id === owner.id)) return;
	let item = messageArtifacts(history, owner).find(a => a.id === id);
	if (!item) {
		const file = owner.files?.find(f => f.generated && f.source === 'artifact-edit' &&
			f.name === target.name && id === owner.id + ':file:' + f.id);
		if (file) item = generatedPreviewPlan(history, owner, file)?.(target.source);
	}
	if (!item?.entry || !item.files || item.files.length < 2) return;
	const path = item.generatedFile?.path ?? item.entry;
	const file = item.files.find(f => f.path === path);
	if (!file || file.content !== target.source || previewEditTarget(item, owner.id).name !== target.name) return;
	return {preview_entry:item.entry, preview_target:path, preview_files:item.files.map(({path,content}) => ({path,content}))};
}

const extractionCache = new Map<string, { source: string; live: boolean; results: ArtifactResult[] }>();
let cachedCharacters = 0;
export function messageArtifacts(history: any, message: any): ArtifactResult[] {
	if (message?.role !== 'assistant' || typeof message.content !== 'string') return [];
	if (isProjectAgentTurn(history?.messages?.[message.parentId], message)) return [];
	const source = message.content;
	const live = message.done === false;
	const old = extractionCache.get(message.id);
	if (old?.source === source && old.live === live) return old.results;
	const results = extractArtifactResults(source, message.id, live);
	if (old) { cachedCharacters -= old.source.length; extractionCache.delete(message.id); }
	if (source.length <= 500_000) {
		extractionCache.set(message.id, { source, live, results }); cachedCharacters += source.length;
		while (extractionCache.size > 64 || cachedCharacters > 2_000_000) {
			const key = extractionCache.keys().next().value!;
			cachedCharacters -= extractionCache.get(key)!.source.length; extractionCache.delete(key);
		}
	}
	return results;
}

export function extractArtifactResults(content: string, messageId = '', unfinished = false): ArtifactResult[] {
	if (!content || (!content.includes('```') && !/<(?:html|svg)\b/i.test(content))) return [];
	let { html, css, js, codeBlocks } = getCodeBlockContents(content);
	const files = artifactFiles(content, unfinished);
	const entry = artifactEntry(files);
	if (entry?.language === 'html') {
		html = files.filter(file => file.language === 'html' && (file.path === entry.path || file.path === 'index.html')).map(file => file.content).join('\n');
		css = files.filter(file => file.language === 'css').map(file => file.content).join('\n');
		js = files.filter(file => file.language === 'js').map(file => file.content).join('\n');
	}
	if (codeBlocks.length === 0 && !entry) {
		const visibleContent = visibleArtifactSource(content);
		const document = visibleContent.match(
			/(?:<!doctype\s+html[^>]*>\s*)?<html\b[^>]*>[\s\S]*?<\/html>/i
		);
		if (document) {
			html = document[0];
			// A raw document already contains its own dependencies.
			css = '';
			js = '';
		} else {
			for (const match of visibleContent.matchAll(/<svg\b[^>]*>[\s\S]*?<\/svg>/gi)) {
				codeBlocks.push({ lang: 'svg', code: match[0] });
			}
		}
	}
	const results: ArtifactResult[] = [];
	if (html) {
		let document = html;
		const styles = css ? `<style>\n${css}\n</style>` : '';
		const scripts = js ? `<script>\n${js}\n</script>` : '';
		if (/<html\b/i.test(html)) {
			if (styles)
				document = /<\/head>/i.test(document)
					? document.replace(/<\/head>/i, `${styles}\n</head>`)
					: `${styles}\n${document}`;
			if (scripts)
				document = /<\/body>/i.test(document)
					? document.replace(/<\/body>/i, `${scripts}\n</body>`)
					: `${document}\n${scripts}`;
		} else {
			document = `<!DOCTYPE html>\n<html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">${styles}</head><body>${html}${scripts}</body></html>`;
		}
		results.push({
			id: `${messageId}:html`,
			type: 'iframe',
			content: document,
			filename: 'artifact.html',
			...(entry ? { files, entry: entry.path } : {}),
			...(unfinished ? { live: true } : {}),
			rawHtml: html,
			rawCss: css,
			rawJs: js
		});
	}
	if (!html && entry) {
		results.push({ id: `${messageId}:html`, type: 'iframe', filename: 'artifact.html',
			content: '<!DOCTYPE html><html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head><body><div id="root"></div></body></html>',
			files, entry: entry.path, ...(unfinished ? { live: true } : {}) });
	}
	for (const [index, block] of codeBlocks.entries()) {
		if (block.lang === 'svg' || (block.lang === 'xml' && /<svg\b/i.test(block.code))) {
			results.push({
				id: `${messageId}:svg:${index}`,
				type: 'svg',
				content: block.code,
				filename: `artifact-${index + 1}.svg`
			});
		}
	}
	return results;
}

export function getConversationArtifacts(
	history: any,
	manualPreviews: ArtifactResult[] = [],
	liveArtifactId: string | null = null,
	includeLive = false
): ArtifactResult[] {
	const messages = history ? createMessagesList(history, history.currentId) : [];
	const results = messages
		.filter((message) => message.role === 'assistant' && (message.done !== false || includeLive || liveArtifactId?.startsWith(`${message.id}:`)))
		.flatMap(message => messageArtifacts(history, message));
	// An explicitly opened unfinished codeblock remains usable until it is replaced or removed.
	for (const preview of manualPreviews) {
		if (
			!results.some((entry) => entry.id === preview.id) &&
			messages.some(
				(message) =>
					message.role === 'assistant' && !isProjectAgentTurn(history.messages[message.parentId], message) &&
					preview.id?.startsWith(`${message.id}:`) &&
					(preview.generatedFile ? ownsGeneratedPreview(message, preview) : message.content?.includes(preview.rawHtml || preview.content))
			)
		)
			results.push(preview.generatedFile || preview.live === false || messages.find(message => preview.id?.startsWith(`${message.id}:`))?.done === false ? preview : { ...preview, live: false });
	}
	const generating = messages.at(-1);
	if (includeLive && generating?.role === 'assistant' && generating.done === false && !results.some(entry => entry.id.startsWith(`${generating.id}:`))) {
		const previous = manualPreviews.find(entry => entry.id === liveArtifactId);
		if (previous && !results.some(entry => entry.id === previous.id) && messages.some(message => previous.id.startsWith(`${message.id}:`) && !isProjectAgentTurn(history.messages[message.parentId], message))) {
			// Regeneration can clear the source before any replacement code arrives.
			results.push({ ...previous, live: false });
		}
	}
	return results;
}
