import { describe, expect, it } from 'vitest';
import { carryUsageSpeed, getMeterMessageId, getRuntimeMeterWindow, getUsageTokensPerSecond, isCheckingChatContext } from './chatUsage';
import { getLastChatUsage, getChatContextWindow, getChatUsageDetails, getUsageContextWindow, getUsagePromptTokens, getUsageTotalTokens, formatUsageTokensPerSecond } from './chatUsage';

describe('long follow-up prefill', () => {
	const pending = {parentId:'followUp', done:false, content:''};
	const previous = {role:'assistant', usage:{input_tokens:2918, output_tokens:29136}};
	const followUp = {parentId:'previous', composerIntegration:{native:null, tools:[]}};
	const messages = {previous, followUp};
	it('starts before progress for long history and stays until output', () => {
		expect(isCheckingChatContext(pending, {messages})).toBe(true);
		expect(isCheckingChatContext({...pending, statusHistory:[{action:'context_check', done:true}]}, {messages})).toBe(true);
		expect(isCheckingChatContext({...pending, content:'<details>'}, {messages})).toBe(false);
		expect(isCheckingChatContext({...pending, done:true}, {messages})).toBe(false);
	});
	it('ignores other branches, first messages and short chats', () => {
		expect(isCheckingChatContext(pending, {messages:{previous}})).toBe(false);
		const short = {messages:{...messages, previous:{role:'assistant',usage:{total_tokens:100}}, other:previous}};
		expect(isCheckingChatContext(pending, short)).toBe(false);
		expect(isCheckingChatContext({...pending,statusHistory:[{action:'context_check',done:false}]}, short)).toBe(true);
	});
	it('leaves media, tool startup and queue indicators alone', () => {
		expect(isCheckingChatContext({...pending,token_usage_eligible:false}, {messages})).toBe(false);
		expect(isCheckingChatContext({...pending,statusHistory:[{action:'hardware_wait',done:false}]}, {messages})).toBe(false);
		expect(isCheckingChatContext(pending, {messages:{previous,followUp:{...followUp,composerIntegration:{native:'music_generation'}}}})).toBe(false);
	});
});

it('uses the requested window only for the model beginning to load', () => {
	const event = {operationId: 'load', action: 'load' as const, phase: 'start' as const,
		filename: 'Qwen.gguf', timestamp: 1, contextWindow: 32768};
	expect(getRuntimeMeterWindow(event, 'local/Qwen')).toBe(32768);
	expect(getRuntimeMeterWindow(event, 'local/Other')).toBeNull();
	expect(getRuntimeMeterWindow({...event, contextWindow: 0}, 'local/Qwen')).toBeNull();
	expect(getRuntimeMeterWindow({...event, phase: 'error'}, 'local/Qwen')).toBeNull();
	expect(getRuntimeMeterWindow({...event, phase: 'success', result: {id:'local/Qwen', n_ctx: 16384}}, 'local/Qwen')).toBe(16384);
});

it('keeps the last measured speed across agent and regular phases of the same reply', () => {
	const draft = { total_tokens: 200, tokens_per_second: 59 };
	const first = carryUsageSpeed(draft, { coding_inference_call: 1, total_tokens: 120, tokens_per_second: 0 });
	expect(first).toEqual({ coding_inference_call: 1, total_tokens: 120, tokens_per_second: 59 });
	const second = carryUsageSpeed(first, { coding_inference_call: 2, total_tokens: 400, tokens_per_second: 44 });
	expect(second.tokens_per_second).toBe(44);
	expect(carryUsageSpeed(second, { total_tokens: 160 })).toEqual({ total_tokens: 160, tokens_per_second: 44 });
	expect(carryUsageSpeed(draft, { total_tokens: 160 })).toEqual({ total_tokens: 160, tokens_per_second: 59 });
	expect(carryUsageSpeed(draft, { tokens_per_second: 0, predicted_per_second: 32 })).toEqual({ tokens_per_second: 0, predicted_per_second: 32 });
	expect(carryUsageSpeed(undefined, { total_tokens: 160 })).toEqual({ total_tokens: 160 });
});

describe('prompt token counts', () => {
	it.each([
		[{prompt_tokens: 100, cache_n: 60}, 100],
		[{input_tokens: 100, input_tokens_details: {cached_tokens: 60}}, 100],
		[{prompt_n: 40, cache_n: 60}, 100],
		[{prompt_tokens: 'invalid', prompt_n: '40', cache_n: '60'}, 100],
		[{prompt_tokens: 0, prompt_n: 40, cache_n: 60}, 0],
		[{prompt_n: -1, cache_n: 60}, 60],
		[null, 0]
	])('uses input including cache exactly once: %j', (usage, expected) => {
		expect(getUsagePromptTokens(usage)).toBe(expected);
	});
});

describe('visual generations do not supply chat token usage', () => {
	const measured = {total_tokens:500, context_window:8192, tokens_per_second:60};
	it.each([
		{token_usage_eligible:false},
		{statusHistory:[{action:'stable_diffusion',done:true}]},
		{statusHistory:[{action:'video_generation',done:false}]},
		{video_generation_features:{video_generation:true}}
	])('ignores media counts and seeded context, including saved chats: %j', extra => {
		const h={currentId:'a',messages:{a:{role:'assistant',done:true,usage:measured,context_window:16384,...extra}}};
		for (const history of [h,JSON.parse(JSON.stringify(h))]) {
			expect(getLastChatUsage(history)).toBeNull();
			expect(getChatContextWindow(history)).toBeNull();
		}
	});
	it('handles older video responses identified by their parent request', () => {
		const h={currentId:'a',messages:{u:{role:'user',video_generation_features:{video_generation:true}},a:{role:'assistant',parentId:'u',usage:measured,done:true}}};
		expect(getLastChatUsage(h)).toBeNull();
		expect(getChatContextWindow(h)).toBeNull();
	});
	it('retains normal metrics in mixed chats without media overwriting them', () => {
		const h:any={currentId:'media',messages:{normal:{role:'assistant',done:true,usage:measured},media:{role:'assistant',parentId:'normal',done:true,usage:{total_tokens:99000,context_window:128000},statusHistory:[{action:'stable_diffusion'}]}}};
		expect(getLastChatUsage(h)).toBe(measured);
		expect(getChatContextWindow(h)).toBe(8192);
		h.messages.next={role:'assistant',parentId:'media',done:false,context_window:32768};h.currentId='next';
		expect(getChatContextWindow(h)).toBe(32768);
		h.messages.next.usage={total_tokens:700,predicted_per_second:75};
		expect(getUsageTotalTokens(getLastChatUsage(h))).toBe(700);
	});
	it.each(['music_generation','web_search','file_generation','sources_retrieved'])('keeps other integrations eligible: %s', action => {
		const h={currentId:'a',messages:{a:{role:'assistant',done:true,usage:measured,statusHistory:[{action}],files:[{type:'image',content_type:'image/png'}]}}};
		expect(getLastChatUsage(h)).toBe(measured);
		expect(getChatContextWindow(h)).toBe(8192);
	});
});

describe('context at request start', () => {
	const makeHistory = () => ({currentId: 'pending', messages: {
		previous: {role: 'assistant', done: true, usage: {context_window: 8192, total_tokens: 100, tokens_per_second: 109}},
		pending: {role: 'assistant', done: false, parentId: 'previous', context_window: 32768, usage: undefined as any}
	}});
	it('updates context immediately without replacing completed totals or speed', () => {
		const h = makeHistory();
		expect(getChatContextWindow(h)).toBe(32768);
		expect(getLastChatUsage(h)).toEqual(h.messages.previous.usage);
		expect(getChatContextWindow(JSON.parse(JSON.stringify(h)))).toBe(32768);
	});
	it('prefers the backend measurement when received', () => {
		const h = makeHistory();
		h.messages.pending.usage = {context_window: 16384};
		expect(getChatContextWindow(h)).toBe(16384);
	});
	it('keeps contexts independent of other chats and model selections', () => {
		const a = makeHistory(), b = makeHistory();
		b.messages.pending.context_window = 65536;
		expect(getChatContextWindow(a)).toBe(32768);
		expect(getChatContextWindow(b)).toBe(65536);
	});
	it('works for the first response before any usage exists', () => {
		expect(getChatContextWindow({currentId: 'a', messages: {a: {role: 'assistant', context_window: 32768, done: false}}})).toBe(32768);
	});
	it('never invents a context for missing or circular history', () => {
		expect(getChatContextWindow(null)).toBeNull();
		expect(getChatContextWindow({currentId: 'a', messages: {a: {role: 'assistant', parentId: 'a'}}})).toBeNull();
	});
});

describe('integer tokens per second display', () => {
	it.each([
		[109.153, '109'], [109.096, '109'], [12.75, '13'],
		[0.1, '<1'], [0, null], [-1, null], [null, null], [Infinity, null], [1_000_000, null]
	])('formats %s as %s', (value, expected) => {
		expect(formatUsageTokensPerSecond(value)).toBe(expected);
	});
});

describe('valid generation speed', () => {
	it.each([
		{ predicted_n: 1, predicted_ms: 0.001, predicted_per_second: 0, tokens_per_second: 0 },
		{ output_tokens: 1, eval_duration: 10_000 },
		{ tokens_per_second: 1_000_000 },
		{ predicted_n: 10_000, predicted_ms: 10, predicted_per_second: 1_000_000 },
	])('ignores invalid samples without erasing prior speed: %j', usage => {
		expect(getUsageTokensPerSecond(usage)).toBeNull();
		expect(carryUsageSpeed({ tokens_per_second: 102 }, usage).tokens_per_second).toBe(102);
	});
	it.each([
		[{ output_tokens: 20, predicted_n: 4, predicted_ms: 40 }, 100],
		[{ eval_count: 2, eval_duration: 50_000_000 }, 40],
		[{ tokens_per_second: 1_000_000, predicted_per_second: 110 }, 110],
		[{ output_tokens: 1, predicted_ms: 50_000 }, 0.02]
	])('accepts valid measurements: %j', (usage, rate) => {
		expect(getUsageTokensPerSecond(usage)).toBe(rate);
	});
});

describe('independent detail rows during generation', () => {
	it.each([
		[undefined, { input: 42, speed: '99' }],
		[{ prompt_tokens: 0, tokens_per_second: 0 }, { input: 42, speed: '99' }],
		[{ cache_n: 16 }, { input: 16, speed: '99' }],
		[{ predicted_per_second: 0.2 }, { input: 0, speed: '<1' }],
		[{ input_tokens: 8, predicted_n: 4, predicted_ms: 500 }, { input: 8, speed: '8' }]
	])('preserves the speed until a new valid measurement arrives: %j', (usage, expected) => {
		const history = { currentId: 'b', messages: {
			a: { role: 'assistant', done: true, usage: { prompt_tokens: 42, tokens_per_second: 99 } },
			b: { role: 'assistant', parentId: 'a', done: false, usage }
		} };
		expect(getChatUsageDetails(history, getMeterMessageId(history) === 'b' ? usage : history.messages.a.usage)).toEqual(expected);
	});
	it('does not borrow a speed from media or an alternate response branch', () => {
		const usage = { input_tokens: 13, tokens_per_second: 0 };
		const history = { currentId: 'reply', messages: {
			media: { role: 'assistant', token_usage_eligible: false, usage: { tokens_per_second: 7 } },
			request: { role: 'user', parentId: 'media' },
			alternate: { role: 'assistant', parentId: 'request', usage: { tokens_per_second: 50 } },
			reply: { role: 'assistant', parentId: 'request', usage }
		} };
		expect(getChatUsageDetails(history, usage)).toEqual({ input: 13, speed: null });
	});
});

describe('live measured usage', () => {
	it('reads successive Terminal calls as replacement contexts, including after reload', () => {
		const reply = {role: 'assistant', project_agent: true, done: false,
			usage: {input_tokens: 850, output_tokens: 70, total_tokens: 920, context_window: 1024, tokens_per_second: 42}};
		const history = {currentId: 'terminal', messages: {terminal: reply}};
		expect(getMeterMessageId(history)).toBe('terminal');
		expect(getUsageTotalTokens(getLastChatUsage(history))).toBe(920);
		reply.usage = {input_tokens: 120, output_tokens: 8, total_tokens: 128, context_window: 1024, tokens_per_second: 12};
		for (const done of [false, true]) {
			reply.done = done;
			const saved = JSON.parse(JSON.stringify(history));
			const usage = getLastChatUsage(saved);
			expect(getUsageTotalTokens(usage)).toBe(128);
			expect(getChatContextWindow(saved)).toBe(1024);
			expect(getChatUsageDetails(saved, usage)).toEqual({input: 120, speed: '12'});
		}
	});

	it('keeps the last displayable reading until a new one exists, including after interruption and reload', () => {
		const messages = {a:{role:'assistant',done:true,generationInterrupted:true,usage:{prompt_tokens:20}},
			b:{role:'user',parentId:'a'}, c:{role:'assistant',parentId:'b',usage:{prompt_tokens:0}}};
		for (const currentId of ['a','b','c']) expect(getMeterMessageId(JSON.parse(JSON.stringify({messages,currentId})))).toBe('a');
		messages.c.usage.prompt_tokens = 15;
		expect(getMeterMessageId({messages,currentId:'c'})).toBe('c');
		expect(getMeterMessageId({messages,currentId:'new'})).toBeNull();
	});
	it('uses active counts and speed before completion, on this branch only', () => {
		const h = {currentId:'active',messages:{
			previous:{role:'assistant',done:true,usage:{total_tokens:200}},
			active:{role:'assistant',done:false,parentId:'previous',usage:{prompt_n:500,predicted_n:30,predicted_per_second:80}},
			other:{role:'assistant',done:false,usage:{total_tokens:9000}}
		}};
		expect(getLastChatUsage(h)).toBe(h.messages.active.usage);
		expect(getUsageTotalTokens(getLastChatUsage(h))).toBe(530);
		h.messages.active.done = true;
		expect(getUsageTotalTokens(getLastChatUsage(h))).toBe(530);
	});
	it('accepts zero measured counts instead of showing an older generation', () => {
		const h = {currentId:'a',messages:{a:{role:'assistant',done:false,usage:{prompt_tokens:12,completion_tokens:0}}}};
		expect(getUsageTotalTokens(getLastChatUsage(h))).toBe(12);
	});
});

describe('generation context persisted with token usage', () => {
	it.each([
		[{prompt_n: 27, predicted_n: 39, context_window: 8192}, 66],
		[{cache_n: 8811, prompt_n: 4565, predicted_n: 3008, context_window: 16384}, 16384],
		[{cache_n: '8811', prompt_n: '4565', predicted_n: '3008'}, 16384],
		[{cache_n: 8811, prompt_n: 4565, predicted_n: 3008, total_tokens: 0}, 16384],
		[{cache_n: 8811, prompt_n: 4565, prompt_tokens: 13376, completion_tokens: 3008}, 16384],
		[{cache_n: 8811, prompt_n: 4565, input_tokens: 13376, output_tokens: 3008, total_tokens: 16384}, 16384],
		[{prompt_tokens: 800, prompt_tokens_details: {cached_tokens: 600}, completion_tokens: 224}, 1024],
		[{cache_n: -1, prompt_n: 27, predicted_n: 39}, 66],
		[{prompt_n: 42, predicted_n: 11, context_window: 8192}, 53],
		[{prompt_tokens: 800, completion_tokens: 224}, 1024],
		[{input_tokens: 800, output_tokens: 224}, 1024],
		[{total_tokens: 120, prompt_n: 27, predicted_n: 39}, 120],
		[{total_tokens: 0, prompt_n: 27, predicted_n: 39}, 66],
		[{prompt_n: '27', predicted_n: '39'}, 66],
		[{prompt_tokens: 'invalid', prompt_n: 27, output_tokens: -1, predicted_n: 39}, 66],
		[{prompt_n: 0, predicted_n: 39}, 39],
		[{context_window: 8192}, 0],
		[null, 0]
	])('calculates totals for normalized and raw llama.cpp usage: %j', (usage, total) => {
		expect(getUsageTotalTokens(usage)).toBe(total);
	});
	it('preserves the recorded context across serialization and model changes', () => {
		const history = {currentId: 'b', messages: {
			a: {role: 'assistant', done: true, usage: {total_tokens: 1000, context_window: 8192}},
			b: {role: 'user', parentId: 'a'}
		}};
		const restored = JSON.parse(JSON.stringify(history));
		expect(getUsageContextWindow(getLastChatUsage(restored))).toBe(8192);
	});
	it('follows only the current branch and ignores unfinished responses', () => {
		const history = {currentId: 'b', messages: {
			a: {role: 'assistant', done: true, usage: {context_window: 4096}},
			b: {role: 'assistant', done: false, parentId: 'a', usage: {context_window: 32768}},
			c: {role: 'assistant', done: true, usage: {context_window: 65536}}
		}};
		expect(getUsageContextWindow(getLastChatUsage(history))).toBe(4096);
	});
	it.each([undefined, null, 0, -1, 'invalid', Infinity])('never invents a context for missing or invalid data: %s', (value) => {
		expect(getUsageContextWindow({context_window: value})).toBeNull();
	});
	it('terminates safely with missing or circular history', () => {
		expect(getLastChatUsage(null)).toBeNull();
		expect(getLastChatUsage({currentId: 'a', messages: {a: {parentId: 'a'}}})).toBeNull();
	});
});
