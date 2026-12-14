import { afterEach, describe, expect, it } from 'vitest';
import { captureLiveReply, clearLiveReplies, liveReply, rememberLiveView, restoreLiveReply, takeLiveView, mergeReplyFiles, recordReplyFiles } from './liveChatReplies';

const capture = (data: object, id = 'A', type = 'chat:completion') =>
	captureLiveReply({ chat_id: id, message_id:'answer', data:{type,data} });
const message = (content = '', done = false) => ({id:'answer',role:'assistant',content,done});
afterEach(clearLiveReplies);

describe('restoring an in-flight conversation', () => {
	it('accepts a rewritten reasoning block even when the cumulative text gets shorter', () => {
		capture({content:'Answer'});
		const m = message('Thinking about the answer...');
		restoreLiveReply('A',m,Infinity);
		expect(m.content).toBe('Answer');
	});
	it('does not roll a newer DB prefix back or replace a persisted final edit', () => {
		capture({content:'Hello'});
		for (const m of [message('Hello world'), message('User edit',true)]) {
			const before = {...m};
			restoreLiveReply('A',m,Infinity);
			expect(m).toEqual(before);
		}
	});
	it('never replaces the user question, other chats, or a stopped reply', () => {
		capture({content:'Answer'});
		for (const [id,m] of [['B',message()],['A',{...message('Question'),role:'user'}],['A',{...message('stopped'),generationInterrupted:true}]] as const) {
			const before = {...m};
			restoreLiveReply(id,m,0);
			expect(m).toEqual(before);
		}
		capture({content:'Private'},'local:test');
		expect(liveReply('local:test','answer')).toBeUndefined();
	});
	it('keeps text across a contentless terminal event and preserves cancellation', () => {
		capture({content:'Last visible words'});
		capture({interrupted:true},'A','chat:tasks:cancel');
		const m = message();
		restoreLiveReply('A',m,0);
		expect(m).toMatchObject({content:'Last visible words',done:true,generationInterrupted:true});
	});
	it('borrows only the last live view, once, and clears it on logout', () => {
		rememberLiveView('A',{},[],'first');
		rememberLiveView('B',{},[],'second');
		expect(takeLiveView('A')).toBeNull();
		expect(takeLiveView('B')?.title).toBe('second');
		expect(takeLiveView('B')).toBeNull();
		rememberLiveView('A',{},[],'third');
		clearLiveReplies();
		expect(takeLiveView('A')).toBeNull();
	});
	it('restores a terminal event without replacing text when no earlier token was received', () => {
		capture({done:true});
		const m = message('Text from storage');
		restoreLiveReply('A',m,0);
		expect(m).toEqual(message('Text from storage',true));
	});
	it('retains usage-only speed across later counts, completion and chat navigation', () => {
		capture({usage:{tokens_per_second:31}});
		capture({usage:{input_tokens:53,tokens_per_second:0}});
		capture({done:true,usage:{input_tokens:53,total_tokens:76}});
		const m = message();
		restoreLiveReply('A',m,0);
		expect(m).toMatchObject({done:true,usage:{input_tokens:53,total_tokens:76,tokens_per_second:31}});
	});
	it('replays incremental attachments without duplicating a file already persisted', () => {
		const buffer = new Map();
		const a = {id:'a'}, b = {url:'/file-b'}, c = {id:'c'};
		recordReplyFiles(buffer,'reply',{replace:false,files:[b]});
		recordReplyFiles(buffer,'reply',{replace:false,files:[c]});
		expect(mergeReplyFiles([b,a],buffer.get('reply'))).toEqual([c,b,a]);
		recordReplyFiles(buffer,'reply',{replace:true,files:[]});
		expect(mergeReplyFiles([a],buffer.get('reply'))).toEqual([]);
		recordReplyFiles(buffer,'reply',{replace:false,files:[c]});
		expect(mergeReplyFiles([a],buffer.get('reply'))).toEqual([c]);
	});
});
