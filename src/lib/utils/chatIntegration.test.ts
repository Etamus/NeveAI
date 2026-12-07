import { describe, expect, it } from 'vitest';
import { localChatModelId, integrationSelection, lastTurnSelection, nextQueueBatch, replaySelection, validSelection } from './chatIntegration';

describe('conversation integration selection', () => {
	const history = (request: object, statusHistory: object[] = []) => ({ currentId: 'reply', messages: {
		user: { role: 'user', ...request }, reply: { role: 'assistant', parentId: 'user', statusHistory }
	} });

	it.each(['web_search', 'deep_search', 'guided_learning', 'file_generation', 'stable_diffusion',
		'model3d_generation', 'video_generation', 'music_generation'])('round-trips %s', id => {
		const selection = integrationSelection({ [id]: true }, ['custom']);
		expect(selection).toEqual({ native: id, tools: [] });
		expect(lastTurnSelection(history({ composerIntegration: selection }))).toEqual(selection);
	});

	it('recognizes deep search even when the web search flag or event is shared', () => {
		expect(integrationSelection({ web_search: true, deep_search: true }).native).toBe('deep_search');
		expect(lastTurnSelection(history({}, [{ action: 'web_search', deep_search: true }]))?.native).toBe('deep_search');
	});

	it('does not resurrect old or inactive tools', () => {
		const none = integrationSelection({});
		expect(lastTurnSelection(history({ composerIntegration: none }, [{ action: 'web_search' }]))).toEqual(none);
		expect(lastTurnSelection(history({}))).toBeUndefined();
		const custom = integrationSelection({}, ['custom']);
		expect(lastTurnSelection(history({ composerIntegration: custom }))).toEqual(custom);
		expect(validSelection({ native: 'unknown', tools: [] })).toBe(false);
	});

	it('replays the saved integration and falls back to the composer for older turns', () => {
		const custom = integrationSelection({}, ['external']);
		const files = integrationSelection({ file_generation: true });
		expect(validSelection({ ...files, tools: ['external'] })).toBe(false);
		expect(replaySelection({ composerIntegration: custom }, files)).toEqual(custom);
		expect(replaySelection({ composerIntegration: files }, custom)).toEqual(files);
		expect(replaySelection({ composerIntegration: { native: 'removed', tools: [] } }, files)).toEqual(files);
		expect(replaySelection({}, custom)).toEqual(custom);
	});

	it('resolves local chat models directly and through presets', () => {
		expect(localChatModelId({ id: 'llm', owned_by: 'llamacpp' })).toBe('llm');
		expect(localChatModelId({ id: 'preset', info: { base_model_id: 'local/llm' } })).toBe('local/llm');
		expect(localChatModelId({ id: 'remote', owned_by: 'openai' })).toBeNull();
		expect(localChatModelId()).toBeNull();
	});

	it('drains compatible prompts together without combining different features or tools', () => {
		const entry = (id: number, features: Record<string, boolean>, tools: string[] = []) =>
			({ id, features, selection: integrationSelection(features, tools) });
		const items = [entry(1, {}), entry(2, {}), entry(3, {web_search: true}), entry(4, {web_search: true}),
			entry(5, {}, ['one']), entry(6, {}, ['two'])];
		const batches = [];
		const queue = [...items];
		while (queue.length) batches.push(queue.splice(0, nextQueueBatch(queue).length).map(item => item.id));
		expect(batches).toEqual([[1, 2], [3, 4], [5], [6]]);
	});
});
