import { applySpeakerCues, clipLength, coverTranscript, editOffsets, extendTimeline, translatedCue,
	type EditAsset, type EditCaption, type EditClip, type EditTimeline } from './videoEdit';

export type StudioAssist = 'color' | 'captions' | 'speakers' | 'speech';
type ProcessTool = 'erase' | 'fps60' | 'remaster' | 'instrumental' | 'vocals';

export function studioToolScope(clips: EditClip[], assets: EditAsset[], keys: string[],
	visible: {index: number; cue: EditCaption}[]) {
	const selected = new Set(keys), media = new Map(assets.map(a => [a.id, a]));
	const includes = (part: string, i: number) => !selected.size || selected.has(part + ':' + i);
	const video: number[] = [], audio: number[] = [];
	clips.forEach((c, i) => {
		if (!c.audioOnly && includes('video', i)) video.push(i);
		if (!c.noAudio && media.get(c.asset)?.audio && includes('audio', i)) audio.push(i);
	});
	const captions = [...new Set(visible.filter(({index,cue}) => includes('caption',index) && cue.text.trim()).map(c => c.index))];
	return {video, audio, captions};
}

export function studioTargetMap(scope: ReturnType<typeof studioToolScope>, clips: EditClip[], assets: EditAsset[]) {
	const media = new Map(assets.map(a => [a.id,a]));
	const within = (indices:number[], max:number) => indices.filter(i => clipLength(clips[i])>=.08 && clipLength(clips[i])<=max);
	const video = within(scope.video,300), speech = within(scope.audio,18000), stems = within(scope.audio,3600);
	return {translate:scope.captions, extend:scope.video, color:within(scope.video,18000), erase:within(scope.video,1800),
		remaster:video, fps60:video.filter(i => {
			const a=media.get(clips[i].asset);
			return a && a.width*a.height<=1920*1080 && a.fps<59.5;
		}), speakers:speech, captions:speech, speech, vocals:stems, instrumental:stems};
}

type AssistResult = {clips?: EditClip[]; grade?: EditClip['grade'];
	cues?: (EditCaption & {speaker?: number; existingIndex?: number})[]; samples?: Record<number,[number,number]>};
type AssistPost = (payload: EditTimeline & {index: number; operation: StudioAssist; speakerCount?: number}) => Promise<AssistResult>;

function speakerSpans(clips: EditClip[], targets: number[]) {
	const bySource=new Map<string,EditClip[]>();
	for (const index of targets) {
		const clip=clips[index], spans=bySource.get(clip.asset) ?? [];
		spans.push(clip); bySource.set(clip.asset,spans);
	}
	return [...bySource.values()].flatMap(spans=>{
		const merged:EditClip[]=[];
		for(const clip of spans.sort((a,b)=>a.start-b.start)) {
			const last=merged.at(-1);
			if(last && clip.start<=last.end+1e-6 && clip.end-last.start<=18000) last.end=Math.max(last.end,clip.end);
			else merged.push({...clip,at:0});
		}
		return merged;
	});
}

export async function applyStudioAssist(before: EditTimeline, targets: number[], operation: StudioAssist,
	post: AssistPost, speakerGroup: () => string, speakerLabel: (n: number) => string, speakerCount?: number,
	selectedVideo?: ReadonlySet<number>) {
	let edit = before;
	const offsets = editOffsets(before.clips), cuts = new Map<number, EditClip[]>();
	// Speaker IDs are local to a diarization run. Analyze adjacent source ranges together,
	// regardless of their timeline order, without analyzing a gap or mixing recordings.
	const jobs=operation==='speakers' ? speakerSpans(before.clips,targets).map(clip=>({index:0,clip}))
		: targets.map(index=>({index,clip:before.clips[index]}));
	for (const {index,clip} of jobs) {
		// The speech endpoint ripples its input project. Isolate the target so overlapping lanes survive.
		const data = await post(operation === 'speech'
			? {...before, clips:[{...clip,at:0}], index:0, operation}
			: {...edit, ...(operation === 'speakers' ? {clips:[clip],speakerCount} : {}), index, operation});
		if (data.clips && operation === 'speech') {
			let cursor=0;
			const keepPicture=!clip.audioOnly && selectedVideo && !selectedVideo.has(index);
			if (data.clips.length===1 && data.clips[0].start===clip.start && data.clips[0].end===clip.end) continue;
			const pieces=data.clips.map(piece => {
				const at=piece.at ?? cursor;
				cursor=at+clipLength(piece);
				return {...clip,start:piece.start,end:piece.end,...(keepPicture ? {audioOnly:true} : {}),
					at:!keepPicture && clip.at == null ? undefined : offsets[index]+at};
			});
			cuts.set(index,keepPicture ? [{...clip,noAudio:true},...pieces] : pieces);
		} else if (data.grade) {
			edit = {...edit, clips:edit.clips.map((c,i) => i === index ? {...c,grade:data.grade} : c)};
		} else if (data.cues) {
			const captions = operation === 'speakers'
				? applySpeakerCues(edit.captions,data.cues,data.samples ?? {},clip.asset,speakerGroup(),speakerLabel)
				: [...edit.captions,...data.cues.filter(c => c.existingIndex === undefined).map(c => ({...c,asset:clip.asset,speechOnly:true}))];
			const coverage = edit.transcriptCoverage ?? [];
			if (!coverage.some(s => s.asset===clip.asset && s.start<=clip.start && s.end>=clip.end) ||
				captions.length !== edit.captions.length || captions.some((c,i) => c !== edit.captions[i]))
				edit = {...edit, captions, transcriptCoverage:coverTranscript(coverage,clip)};
		}
	}
	return cuts.size ? {...edit,clips:before.clips.flatMap((c,i) => cuts.get(i) ?? [c])} : edit;
}

export async function processStudioClips(before: EditTimeline, targets:number[], operation:ProcessTool,
	derive:(route:string,payload:object)=>Promise<EditAsset>, masks?:Map<number,{anchor:number;selection:string}>) {
	if(operation==='erase' && targets.some(i=>!masks?.get(i)?.selection)) throw Error('Select the subject in the clip.');
	const processed=new Map<number,EditAsset>();
	for(const index of targets) {
		const {asset,start,end}=before.clips[index];
		processed.set(index,await derive('/media/'+asset+'/process',{operation,start,end,...masks?.get(index)}));
	}
	const captions = [...before.captions], coverage = [...(before.transcriptCoverage ?? [])];
	const clips = before.clips.map((clip,i) => {
		const asset = processed.get(i);
		if (!asset) return clip;
		const end = Math.min(asset.duration, clipLength(clip));
		const rebase = (span: {start:number;end:number}) => ({
			start:Math.max(0,span.start-clip.start), end:Math.min(end,span.end-clip.start)
		});
		for (const c of before.captions) {
			if (c.asset !== clip.asset) continue;
			const times = rebase(c);
			if (times.end > times.start) captions.push({...c,...times,asset:asset.id,
				voiceSample:c.voiceSample && c.voiceSample[0]>=clip.start && c.voiceSample[1]<=clip.start+end ?
					[c.voiceSample[0]-clip.start,c.voiceSample[1]-clip.start] : undefined});
		}
		for (const s of before.transcriptCoverage ?? []) {
			if (s.asset !== clip.asset) continue;
			const times = rebase(s);
			if (times.end > times.start) coverage.push({...times,asset:asset.id});
		}
		return {...clip, asset:asset.id, start:0, end};
	});
	return {...before, clips, captions, transcriptCoverage:coverage};
}

export async function translateStudioCues(before: EditTimeline, indices:number[], translate:(texts:string[])=>Promise<string[]>) {
	const texts=await translate(indices.map(i=>before.captions[i].text));
	if(texts.length!==indices.length || texts.some(t=>typeof t!=='string' || !t.trim())) throw Error('Could not translate captions.');
	const byIndex=new Map(indices.map((i,n)=>[i,texts[n]]));
	return {...before,captions:before.captions.flatMap((cue,i)=>byIndex.has(i)?translatedCue(cue,byIndex.get(i)!):[cue])};
}

export function applyExtensions(clips: EditClip[], additions: {index:number; anchor:number; asset:EditAsset}[]) {
	const offsets = editOffsets(clips);
	const cut = (p: typeof additions[number]) => offsets[p.index] + p.anchor - clips[p.index].start;
	// A ripple can split another target. Track its original occurrence, not just its asset ID.
	const origin = Symbol();
	let result: (EditClip & {[origin]?:number})[] = clips.map((c,i) => ({...c,[origin]:i}));
	for (const p of [...additions].sort((a,b) => cut(b)-cut(a))) {
		const i = result.findIndex(c => c[origin]===p.index && c.start<=p.anchor && c.end>=p.anchor);
		if (i<0) throw Error('Invalid scene extension.');
		result = extendTimeline(result,i,p.anchor,p.asset.id,Math.min(5,p.asset.duration)).clips;
	}
	return result.map(({[origin]:_,...clip}) => clip);
}
