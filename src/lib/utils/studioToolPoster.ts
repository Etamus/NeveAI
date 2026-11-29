import { clipLength, editOffsets, type EditClip } from './videoEdit';

export function studioToolPoster(clips: EditClip[], selected: number[]) {
	const starts = editOffsets(clips);
	const wanted = new Set(selected);
	const candidates = clips.flatMap((clip, i) =>
		clipLength(clip) > 0 && (!wanted.size || wanted.has(i)) ? [{ clip, at: starts[i] }] : []);
	if (!candidates.length) return null;
	const start = Math.min(...candidates.map(c => c.at));
	const end = Math.max(...candidates.map(c => c.at + clipLength(c.clip)));
	const middle = (start + end) / 2;
	const visual = candidates.filter(({clip}) => !clip.audioOnly);
	let distance = Infinity, best: {asset: string; time: number; lane: number} | null = null;
	for (const {clip, at} of visual.length ? visual : candidates) {
		const local = Math.max(0, Math.min(clipLength(clip) - .001, middle - at));
		const gap = Math.abs(middle - (at + local));
		const lane = clip.lane ?? 0;
		if (gap < distance || (gap === distance && lane >= (best?.lane ?? 0))) {
			distance = gap;
			best = {asset: clip.asset, time: clip.start + local, lane};
		}
	}
	return best;
}
