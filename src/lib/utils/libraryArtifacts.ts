import { openDB } from 'idb';
import { NEVEAI_API_BASE_URL } from '$lib/constants';
import { artifactDisplayName, extractArtifactResults, generatedPreviewPlan, type ArtifactResult } from './artifactResults';
import { getFileById, getFileContentById } from '$lib/apis/files';
import { getRenderedPoster, renderedPosterKey } from './artifacts/poster';
import { rememberPoster, warmPoster } from './libraryPosterImages';

type Source = { id:string; chat_id:string; updated_at:number; created_at:number;
	edit_file_id?:string; filename?:string; display_name?:string; content_type?:string; has_project?:boolean };
export type LibraryFile = {
	id: string;
	filename: string;
	meta?: { content_type?: string; size?: number; data?: { source?: string } };
	created_at?: number;
	updated_at?: number;
	artifactSource?: Source;
	artifactId?: string;
};
export function libraryKind(file: LibraryFile) {
	if (file.artifactSource) return 'artifact';
	const mime = file.meta?.content_type?.toLowerCase().split(';')[0];
	if (file.meta?.data?.source === 'neve-model3d' || mime === 'model/gltf-binary' || /\.glb$/i.test(file.filename)) return 'mesh';
	const kind = mime?.split('/')[0];
	return kind === 'image' || kind === 'video' || kind === 'audio' ? kind : 'document';
}
const db = async () => {
	try {
		return await openDB('neve-library-artifacts-v1', 1, {upgrade(store) {store.createObjectStore('index');}});
	} catch { return undefined; } // Storage can be disabled in private browsing.
};
const key = (user:string, row:Source) => JSON.stringify([3, user, row.id]);
async function request(path:string, signal?:AbortSignal) {
	const response=await fetch(NEVEAI_API_BASE_URL+'/files/artifact-sources'+path,{headers:{Authorization:'Bearer '+localStorage.token},signal,cache:'no-cache'});
	if (response.status === 404) return path ? { content: '' } : [];
	if (!response.ok) throw new Error('HTTP '+response.status);
	return response.json();
}
const recentSources = new Map<string, { size: number; items: ArtifactResult[] }>();
let recentSize = 0;
export async function readLibraryArtifact(row:Source, signal?:AbortSignal, user = '', refresh = false) {
	signal?.throwIfAborted();
	const sourceKey = JSON.stringify([key(user, row), row.updated_at ?? row.created_at]);
	const hit = user && recentSources.get(sourceKey);
	if (hit && !refresh) return hit.items;
	let content: string;
	let items: ArtifactResult[];
	if (row.edit_file_id) {
		const [data, file] = await Promise.all([
			getFileContentById(row.edit_file_id, signal),
			row.has_project ? getFileById(localStorage.token, row.edit_file_id) : undefined
		]);
		if (!data) return [];
		content = new TextDecoder().decode(data);
		const preview = generatedPreviewPlan(undefined, {id:row.id}, {
			generated:true, source:'artifact-edit', id:row.edit_file_id, name:row.filename,
			display_name:row.display_name, content_type:row.content_type, coding_project:file?.meta?.coding_project
		});
		items = preview ? [preview(content)] : [];
	} else {
		const detail = await request('/'+encodeURIComponent(row.id),signal);
		content = typeof detail?.content === 'string' ? detail.content : '';
		const prefix = row.chat_id + '-';
		items = extractArtifactResults(content, row.id.startsWith(prefix) ? row.id.slice(prefix.length) : row.id);
	}
	signal?.throwIfAborted();
	const previous = recentSources.get(sourceKey);
	if (previous) { recentSize -= previous.size; recentSources.delete(sourceKey); }
	if (user && items.length && content.length < 500_000) {
		recentSources.set(sourceKey, { size: content.length, items });
		recentSize += content.length;
		while (recentSize > 2_000_000 || recentSources.size > 64) {
			const oldest = recentSources.keys().next().value!;
			recentSize -= recentSources.get(oldest)!.size;
			recentSources.delete(oldest);
		}
	}
	return items;
}

export async function resolveLibraryArtifact(file: LibraryFile, signal: AbortSignal, user: string, refresh = true) {
	const items = await readLibraryArtifact(file.artifactSource!, signal, user, refresh);
	const item = items.find(item => item.id === file.artifactId);
	if (!item) throw new Error('Artifact not found');
	return item;
}

// Resolve only visited thumbnails; an existing index need not re-read every conversation.
const posterKeys = new Map<string, string>();
const posterVersion = (user: string, file: LibraryFile) =>
	JSON.stringify([user, file.id, file.updated_at ?? file.created_at]);
export function knownLibraryPosterKey(user: string, file: LibraryFile) {
	const version = posterVersion(user, file);
	const id = posterKeys.get(version);
	if (id) { posterKeys.delete(version); posterKeys.set(version, id); }
	return id;
}
export async function loadLibraryArtifactPoster(
	user: string, file: LibraryFile, signal: AbortSignal, watch: (id: string) => void
) {
	let id = knownLibraryPosterKey(user, file);
	let item: ArtifactResult | undefined;
	if (!id) {
		item = await resolveLibraryArtifact(file, signal, user, false);
		id = await renderedPosterKey(item);
		signal.throwIfAborted();
		posterKeys.set(posterVersion(user, file), id);
		if (posterKeys.size > 250) posterKeys.delete(posterKeys.keys().next().value!);
	}
	watch(id);
	if (warmPoster(id)?.captured) return;
	const rendered = await getRenderedPoster(id);
	signal.throwIfAborted();
	if (rendered) await rememberPoster(id, rendered, 'stored', signal);
	else if (!warmPoster(id)) {
		const markup = artifactPoster(item ?? await resolveLibraryArtifact(file, signal, user, false));
		if (markup) await rememberPoster(id, new Blob([markup], { type: 'image/svg+xml' }), 'fallback', signal);
	}
}

// Display only as an image: SVG image documents cannot execute scripts or load remote resources.
// Strip active nodes before serialization as well, and freeze declarative animation.
export function artifactPoster(item:ArtifactResult) {
	const doc=document.implementation.createHTMLDocument('');
	doc.documentElement.innerHTML=item.content;
	doc.querySelectorAll('script,iframe,object,embed,link,meta,base,form,video,audio,animate,animateTransform,set').forEach(n=>n.remove());
	for (const el of doc.querySelectorAll('*')) for(const attr of [...el.attributes]) {
		if (/^on/i.test(attr.name) || (['src','srcset','href','xlink:href','poster'].includes(attr.name) && !attr.value.startsWith('#') && !/^data:image\/(?:png|webp|jpeg);base64,/i.test(attr.value))) el.removeAttribute(attr.name);
	}
	const root=doc.body;
	if(!root.textContent?.trim() && !root.querySelector('svg,img,canvas')) {
		const pre=document.createElement('pre'); pre.textContent=item.files?.find(f=>f.path===item.entry)?.content.slice(0,1200) || item.content.slice(0,1200);
		root.append(pre);
	}
	const freeze=doc.createElement('style');
	freeze.textContent='*{animation:none!important;transition:none!important}';
	doc.head.append(freeze);
	const body=new XMLSerializer().serializeToString(doc.documentElement);
	if(body.length>800000) return '';
	return '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600" viewBox="0 0 800 600"><foreignObject width="800" height="600"><div xmlns="http://www.w3.org/1999/xhtml" style="height:600px;overflow:hidden;background:white;color:#222"><style>*{animation:none!important;transition:none!important}svg{max-width:100%}</style>'+body+'</div></foreignObject></svg>';
}

export async function libraryArtifacts(user:string,signal:AbortSignal) {
	const rows:Source[]=await request('',signal);
	if (!Array.isArray(rows)) return [];
	const cache=await db();
	try {
		const files=[];
		for (const row of rows) {
			signal.throwIfAborted();
			if (row.edit_file_id && row.filename) {
				files.push({id:'artifact:'+row.id, filename:row.display_name || row.filename,
					created_at:row.created_at, updated_at:row.updated_at, artifactSource:row,
					artifactId:row.id+':file:'+row.edit_file_id, meta:{content_type:row.content_type}});
				continue;
			}
			const id=key(user,row);
			let saved=await cache?.get('index',id).catch(() => undefined);
			if (!saved || saved.revision!==row.updated_at) {
				const items=await readLibraryArtifact(row,signal,user);
				signal.throwIfAborted();
				saved={revision:row.updated_at,items:items.map(item=>({id:item.id,name:artifactDisplayName(item)}))};
				await cache?.put('index',saved,id).catch(() => undefined);
			}
			for (const item of saved.items) files.push({id:'artifact:'+row.id+':'+item.id,filename:item.name,created_at:row.created_at,updated_at:row.updated_at,
				artifactSource:row,artifactId:item.id,meta:{content_type:'text/html'}});
		}
		return files;
	} finally {cache?.close();}
}
