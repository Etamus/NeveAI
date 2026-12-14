import { afterEach, expect, it, vi } from 'vitest';
import { get } from 'svelte/store';
import { createLiveTokenUsage, sharedTokenUsage } from './liveTokenUsage';

afterEach(() => { vi.useRealTimers(); });
it('counts only the latest reading per active reply of the same local model', () => {
	vi.useFakeTimers();
	const store = createLiveTokenUsage();
	const capture = (chat: string,id: string,model: string,tokens: number) => store.capture({
		chat_id:chat,message_id:id,data:{type:'chat:completion',data:{model,usage:{total_tokens:tokens,context_window:8192}}}
	});
	capture('one','a','local/m',200);
	capture('two','a','local/m',400);
	expect(sharedTokenUsage(get(store),'local/m','one','a')?.others).toBe(400);
	capture('two','a','local/m',500);
	expect(sharedTokenUsage(get(store),'local/m','one','a')?.others).toBe(400);
	capture('two','b','local/m',100);
	capture('else','x','local/another',800);
	capture('api','a','remote/m',900);
	vi.advanceTimersByTime(500);
	const summary = () => sharedTokenUsage(get(store),'local/m','one','a');
	expect(summary()).toEqual({own:200,others:600,capacity:8192});
	store.capture({chat_id:'two',message_id:'b',data:{type:'chat:tasks:cancel'}});
	expect(summary()?.others).toBe(500);
	store.capture({chat_id:'two',message_id:'a',data:{type:'chat:completion',data:{done:true,model:'local/m',usage:{total_tokens:800,context_window:8192}}}});
	expect(summary()).toBeNull();
	capture('one','a','local/m',300);
	vi.advanceTimersByTime(500);
	expect(summary()).toBeNull();
	expect(sharedTokenUsage(get(store),'local/m','one','new-reply')).toBeNull();
	store.capture({chat_id:'one',message_id:'a',data:{type:'chat:completion',data:{done:true}}});
	capture('one','new-reply','local/m',10);
	vi.advanceTimersByTime(500);
	expect(sharedTokenUsage(get(store),'local/m','one','new-reply')).toBeNull();
	store.clear();
	expect(get(store)).toEqual([]);
});

it('uses the runtime model reported by a coding review even when the chat has a preset ID', () => {
	const store = createLiveTokenUsage();
	const capture = (chat: string, model: string, tokens: number, coding_inference_call?: number) => store.capture({
		chat_id: chat, message_id: 'reply', data: { type: 'chat:completion', data: { model, usage: {
			total_tokens: tokens, context_window: 8192, coding_inference_call
		} } }
	});
	capture('editing', 'local/qwen', 200, 1);
	capture('chatting', 'local/qwen', 400);
	capture('separate', 'local/other', 800);
	expect(sharedTokenUsage(get(store), 'my-coding-preset', 'editing', 'reply', 8192))
		.toEqual({ own: 200, others: 400, capacity: 8192 });
});
