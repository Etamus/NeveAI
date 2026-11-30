import { describe, expect, it } from 'vitest';
import { integrationSelection, lastTurnSelection, validSelection } from './chatIntegration';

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
});
