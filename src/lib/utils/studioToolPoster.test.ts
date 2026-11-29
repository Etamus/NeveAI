import { describe, expect, it } from 'vitest';
import { studioToolPoster } from './studioToolPoster';
import type { EditClip } from './videoEdit';

const clip = (asset: string, start: number, end: number, extra: Partial<EditClip> = {}): EditClip =>
	({ asset, start, end, zoom: 1, gain: 1, ...extra });

describe('Studio tool artwork', () => {
	const sequence = [clip('one', 1, 5), clip('two', 30, 50)];
	it('uses the source time halfway through the trimmed selection', () => {
		expect(studioToolPoster(sequence, [1])).toMatchObject({asset:'two', time:40});
	});
	it('uses the composed timeline midpoint without a selection', () => {
		expect(studioToolPoster(sequence, [])).toMatchObject({asset:'two', time:38});
	});
	it('prefers the highest visible video layer to a simultaneous audio clip', () => {
		const stack = [clip('base',0,10,{at:0}), clip('over',20,22,{at:4,lane:1}), clip('audio',0,10,{at:0,lane:2,audioOnly:true})];
		expect(studioToolPoster(stack, [])).toMatchObject({asset:'over', time:21});
		expect(studioToolPoster([], [])).toBeNull();
	});
});
