import { expect, it } from 'vitest';
import { captionRuns, editOffsets, emptyTimeline, visibleCaptionEntries } from './videoEdit';
import { prepareTimelineMove, selectTimelineItem } from './studioTimelineMove';

const items = ['video:0','video:1','audio:0','audio:1','caption:0','caption:1'].map((key,i) => ({
	key, left: i%2*10, right: i%2*10+10, top: Math.floor(i/2)*8, bottom: Math.floor(i/2)*8+8
}));
it('extends the range in either direction and toggles only the clicked item with Ctrl', () => {
	for (const [first,last] of [[0,5],[5,0]]) {
		const range=selectTimelineItem(items,[items[first].key],items[first],items[last],true,false);
		expect(new Set(range)).toEqual(new Set(items.map(i=>i.key)));
		expect(selectTimelineItem(items,range,items[first],items[2],false,true)).toEqual(range.filter(k=>k!==items[2].key));
	}
	expect(selectTimelineItem(items,['video:0'],items[0],items[1],true,false)).toEqual(['video:0','video:1']);
});

it('moves linked A/V once, detached audio and CC together to zero without changing source cuts', () => {
	const timeline=emptyTimeline();
	timeline.clips=[
		{asset:'a',at:4,start:10,end:13,lane:0,gain:1,zoom:1},
		{asset:'b',at:8,start:0,end:1,lane:1,gain:1,zoom:1,audioOnly:true}
	];
	timeline.captions=[
		{asset:'a',start:11,end:12,text:'A'},
		{asset:'timeline',start:5,end:6,text:'B'}
	];
	const entries=visibleCaptionEntries(timeline.captions,[
		...captionRuns(timeline.clips,editOffsets(timeline.clips)).map(r=>({...r,speechOnly:false})),
		{asset:'timeline',at:0,start:0,end:9,lane:0,speechOnly:false}
	]);
	const keys=['video:0','audio:0','audio:1','caption:0','caption:1'];
	const moved=prepareTimelineMove(timeline,keys,entries).apply(-30,0)!;
	expect(editOffsets(moved.timeline.clips)).toEqual([0,4]);
	expect(moved.timeline.captions[0]).toEqual(timeline.captions[0]);
	expect(moved.timeline.captions[1]).toMatchObject({start:1,end:2});
	expect(editOffsets(timeline.clips)).toEqual([4,8]);
	const captionsOnly=prepareTimelineMove(timeline,['caption:0','caption:1'],entries).apply(-5,0)!;
	expect(captionsOnly.timeline.captions.map(c=>[c.asset,c.start,c.end])).toEqual([['timeline',0,1],['timeline',0,1]]);
	expect(captionsOnly.timeline.clips).toBe(timeline.clips);
});
