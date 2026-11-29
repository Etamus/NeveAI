import { captionRuns, clipLength, editOffsets, visibleCaptionEntries, type EditTimeline } from './videoEdit';

export type Hit = { key: string; left: number; right: number; top: number; bottom: number };

export function selectTimelineItem(items: Hit[], current: string[], anchor: Hit | undefined,
	target: Hit, range: boolean, toggle: boolean) {
	if (range && anchor && current.includes(anchor.key)) {
		const left = Math.min(anchor.left, target.left), right = Math.max(anchor.right, target.right);
		const top = Math.min(anchor.top, target.top), bottom = Math.max(anchor.bottom, target.bottom);
		const hits = items.filter(h => h.right > left && h.left < right && h.bottom > top && h.top < bottom);
		return [...new Set([...(toggle ? current : []), ...hits.map(h => h.key), target.key])];
	}
	if (!toggle) return [target.key];
	return current.includes(target.key) ? current.filter(k => k !== target.key) : [...current, target.key];
}

export function prepareTimelineMove(edit: EditTimeline, keys: string[],
	entries: ReturnType<typeof visibleCaptionEntries>) {
	const clips = new Set<number>(), cues = new Set<number>();
	for (const key of keys) {
		const [part, id] = key.split(':'), index = Number(id);
		if (part === 'caption' && edit.captions[index]) cues.add(index);
		else if ((part === 'audio' || part === 'video') && edit.clips[index]) clips.add(index);
	}
	const offsets = editOffsets(edit.clips);
	let first = Infinity, last = 0, lowLane = 5, highLane = 0;
	for (const index of clips) {
		const clip = edit.clips[index], lane = clip.lane ?? 0;
		first = Math.min(first, offsets[index]); last = Math.max(last, offsets[index] + clipLength(clip));
		lowLane = Math.min(lowLane, lane); highLane = Math.max(highLane, lane);
	}
	const spans = (list: typeof entries) => {
		const byCue = new Map<number, { start: number; end: number }[]>();
		for (const { index, run, cue } of list) {
			if (!cues.has(index)) continue;
			const start = run.at + Math.max(run.start, cue.start) - run.start;
			const end = run.at + Math.min(run.end, cue.end) - run.start;
			const group = byCue.get(index) ?? [];
			group.push({start, end}); byCue.set(index, group);
		}
		for (const group of byCue.values()) group.sort((a,b) => a.start-b.start || a.end-b.end);
		return byCue;
	};
	const before = spans(entries);
	for (const group of before.values()) for (const span of group) {
		first = Math.min(first, span.start); last = Math.max(last, span.end);
	}
	function constrain(time: number, lane: number) {
		return { time: Number.isFinite(first) ? Math.max(-first, Math.min(18000-last, time)) : 0,
			lane: clips.size ? Math.max(-lowLane, Math.min(5-highLane, lane)) : 0 };
	}
	function apply(time: number, lane: number) {
		const delta = constrain(time, lane);
		if (!delta.time && !delta.lane) return null;
		// Freeze implicit sequence offsets before moving anything, including the clip at zero.
		const moved = clips.size ? edit.clips.map((c,i) => clips.has(i)
			? {...c, at: offsets[i]+delta.time, lane: (c.lane ?? 0)+delta.lane}
			: c.at == null ? {...c, at: offsets[i]} : c) : edit.clips;
		if (!cues.size) return { timeline: {...edit, clips: moved}, keys };
		const source = edit.captions.filter((c,i) => cues.has(i) && c.asset !== 'timeline');
		const runs = [false,true].flatMap(speechOnly => source.some(c => !!c.speechOnly === speechOnly)
			? captionRuns(moved, editOffsets(moved), speechOnly).map(r => ({...r,speechOnly})) : []);
		const after = spans(visibleCaptionEntries(edit.captions,runs));
		const captions = [...edit.captions], selection = [...keys];
		for (const i of cues) {
			const cue = captions[i], visible = before.get(i) ?? [], followed = after.get(i) ?? [];
			if (cue.asset === 'timeline') {
				captions[i] = {...cue, start: cue.start+delta.time, end: cue.end+delta.time};
				continue;
			}
			// Keep the source link if the supporting media already moved every occurrence.
			if (visible.length === followed.length && visible.every((v,j) =>
				Math.abs(v.start+delta.time-followed[j].start)<1e-6 && Math.abs(v.end+delta.time-followed[j].end)<1e-6)) continue;
			visible.forEach((v,j) => {
				const shifted = {...cue, asset:'timeline', speechOnly:false, start:v.start+delta.time, end:v.end+delta.time};
				if (!j) captions[i] = shifted;
				else { selection.push('caption:'+captions.length); captions.push(shifted); }
			});
		}
		return captions.length > 32768 ? null : {timeline: {...edit, clips:moved, captions}, keys:selection};
	}
	return {clips, cues, constrain, apply};
}
