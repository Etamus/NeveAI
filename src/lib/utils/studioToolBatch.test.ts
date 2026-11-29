import { describe, expect, it, vi } from 'vitest';
import { applyExtensions, applyStudioAssist, processStudioClips, studioTargetMap, studioToolScope, translateStudioCues } from './studioToolBatch';
import { emptyTimeline, type EditAsset, type EditClip } from './videoEdit';

const asset=(id:string, audio=true):EditAsset=>({id,name:id,width:640,height:480,fps:30,duration:10,audio});
const clip=(asset:string, start=0, end=5):EditClip=>({asset,start,end,gain:1,zoom:1});
const clips=[clip('a'),clip('b'),{...clip('a',4,8),at:2,lane:1,audioOnly:true}];
const captions=['one','two',' '].map((text,i)=>({asset:'a',start:i,end:i+1,text}));
const before={...emptyTimeline(),clips,captions};
const visible=[...captions.map((cue,index)=>({cue,index})),{cue:captions[0],index:0}];
const assets=[asset('a'),asset('b',false)];
const targets=(keys:string[])=>studioTargetMap(studioToolScope(clips,assets,keys,visible),clips,assets);

describe('Studio tool scope and operations',()=>{
	it('uses each selected track independently; an incompatible selection never falls back to all',()=>{
		const mixed=targets(['caption:1','video:1','audio:2','audio:1','video:2','audio:2']);
		expect(mixed.color).toEqual([1]);
		expect(mixed.speakers).toEqual([2]);
		expect(mixed.translate).toEqual([1]);
		expect(targets(['caption:0']).erase).toEqual([]);
		expect(targets(['video:0']).vocals).toEqual([]);
		expect(targets(['audio:0']).translate).toEqual([]);
	});
	it('with no selection, uses all compatible occurrences and distinct visible nonempty cues',()=>{
		const all=targets([]);
		expect(all.remaster).toEqual([0,1]);
		expect(all.speech).toEqual([0,2]);
		expect(all.translate).toEqual([0,1]);
	});
	it('filters unsupported duration, frame rate and resolution per target',()=>{
		const c=[clip('long',0,305),clip('fast'),clip('large'),clip('valid')];
		const a=[asset('long'),{...asset('fast'),fps:60},{...asset('large'),width:3840,height:2160},asset('valid')];
		const plan=studioTargetMap(studioToolScope(c,a,[],[]),c,a);
		expect(plan.fps60).toEqual([3]); expect(plan.remaster).toEqual([1,2,3]);
	});
	it('grades every selected video occurrence and leaves other clips alone',async()=>{
		const post=vi.fn(async({index}:{index:number})=>({grade:{contrast:1,brightness:index/10,saturation:1}}));
		const edit=await applyStudioAssist(before,[0,1],'color',post,()=>'',String);
		expect(post.mock.calls.map(([p])=>p.index)).toEqual([0,1]);
		expect(edit.clips.map(c=>c.grade?.brightness)).toEqual([0,.1,undefined]);
		expect(edit.clips[2]).toBe(clips[2]); expect(clips[0].grade).toBeUndefined();
	});
	it('diarizes four adjacent cuts once; local speaker numbers from another asset are not identities',async()=>{
		const cuts=[clip('a',2,4),clip('b',0,4),clip('a',0,2),clip('a',4,6),clip('a',6,8),clip('a',3,5)];
		let group=0;
		const post=vi.fn(async(p:{clips:EditClip[];speakerCount?:number;index:number;captions:unknown[]})=>({
			cues:[1,2,3,4].map((speaker,i)=>({...captions[0],start:i,end:i+1,speaker}))
		}));
		const edit=await applyStudioAssist({...before,clips:cuts,captions:[]},[0,1,2,3,4,5],'speakers',post,()=>String(++group),String,4);
		expect(post.mock.calls.map(([p])=>[p.clips[0].asset,p.clips[0].start,p.clips[0].end,p.index,p.speakerCount,p.captions.length]))
			.toEqual([['a',0,8,0,4,0],['b',0,4,0,4,4]]);
		expect(new Set(edit.captions.map(c=>c.speakerKey)).size).toBe(8);
		expect(edit.transcriptCoverage).toEqual([{asset:'a',start:0,end:8},{asset:'b',start:0,end:4}]);
		expect(cuts[2].end).toBe(2);
	});
	it('never bridges an unselected source interval for speaker analysis',async()=>{
		const cuts=[clip('a',0,2),clip('a',2,4),clip('a',4,6)];
		const post=vi.fn(async(_p:{clips:EditClip[]})=>({cues:[]}));
		await applyStudioAssist({...before,clips:cuts},[0,2],'speakers',post,()=>'',String);
		expect(post.mock.calls.map(([p])=>[p.clips[0].start,p.clips[0].end])).toEqual([[0,2],[4,6]]);
	});
	it('cuts isolated occurrences, not other lanes at the same time',async()=>{
		const post=vi.fn(async(p:{clips:EditClip[]})=>({clips:[{...p.clips[0],end:p.clips[0].start+1,at:0}]}));
		const edit=await applyStudioAssist(before,[0,2],'speech',post,()=>'',String);
		expect(post.mock.calls.map(([p])=>p.clips.length)).toEqual([1,1]);
		expect(edit.clips.map(c=>[c.start,c.end,c.at])).toEqual([[0,1,undefined],[0,5,undefined],[4,5,2]]);
		expect(edit.clips[1]).toBe(clips[1]);
	});
	it('positions successive speech pieces with no at after the preceding kept duration',async()=>{
		const edit=await applyStudioAssist(before,[2],'speech',async()=>({clips:[
			clip('a',4,4.5),clip('a',5,6),clip('a',7,8)
		]}),()=>'',String);
		expect(edit.clips.slice(2).map(c=>c.at)).toEqual([2,2.5,3.5]);
	});
	it('keeps the picture intact when cutting only the audio half of a linked occurrence',async()=>{
		const edit=await applyStudioAssist(before,[0],'speech',async()=>({clips:[clip('a',1,2),clip('a',3,5)]}),
			()=>'',String,undefined,new Set([1]));
		expect(edit.clips[0]).toEqual({...clips[0],noAudio:true});
		expect(edit.clips.slice(1,3).map(c=>[c.audioOnly,c.start,c.end,c.at])).toEqual([[true,1,2,0],[true,3,5,1]]);
		expect(edit.clips.slice(3)).toEqual(clips.slice(1));
	});
	it('translates only the selected cue indices and rejects incomplete responses',async()=>{
		const translate=vi.fn(async()=>['dois']);
		const edit=await translateStudioCues(before,targets(['video:1','caption:1']).translate,translate);
		expect(translate).toHaveBeenCalledWith(['two']);
		expect(edit.captions.map(c=>c.text)).toEqual(['one','dois',' ']);
		expect(edit.captions[0]).toBe(captions[0]);
		await expect(translateStudioCues(before,[1],async()=>[])).rejects.toThrow();
	});
	it('requires an independent mask and source-frame anchor for each erase target',async()=>{
		const derive=vi.fn(async(_route:string,_p:object)=>asset('first')).mockResolvedValueOnce(asset('first')).mockResolvedValueOnce(asset('second'));
		const masks=new Map([[0,{anchor:1,selection:'mask-a'}]]);
		await expect(processStudioClips(before,[0,1],'erase',derive,masks)).rejects.toThrow();
		expect(derive).not.toHaveBeenCalled();
		masks.set(1,{anchor:2,selection:'mask-b'});
		const edit=await processStudioClips(before,[0,1],'erase',derive,masks);
		expect(derive.mock.calls).toEqual([
			['/media/a/process',{start:0,end:5,operation:'erase',anchor:1,selection:'mask-a'}],
			['/media/b/process',{start:0,end:5,operation:'erase',anchor:2,selection:'mask-b'}]]);
		expect(edit.clips.map(c=>c.asset)).toEqual(['first','second','a']);
		expect(edit.clips[2]).toBe(clips[2]);
	});
	it('does not apply partial process results after an error',async()=>{
		const derive=vi.fn().mockResolvedValueOnce(asset('first')).mockRejectedValueOnce(Error('failed'));
		await expect(processStudioClips(before,[0,1],'remaster',derive)).rejects.toThrow('failed');
		expect(before.clips.map(c=>c.asset)).toEqual(['a','b','a']);
	});
	it('inserts extensions at the original anchors of repeated, overlapping source occurrences',()=>{
		const c=[{...clip('a',0,10),at:0},{...clip('a',0,8),at:3,lane:1}];
		const result=applyExtensions(c,[{index:0,anchor:2,asset:asset('x')},{index:1,anchor:3,asset:asset('y')}]);
		expect(result.find(c=>c.asset==='x')).toMatchObject({at:2,lane:undefined});
		expect(result.find(c=>c.asset==='y')).toMatchObject({at:11,lane:1});
		expect(c.map(c=>[c.start,c.end])).toEqual([[0,10],[0,8]]);
	});
});
