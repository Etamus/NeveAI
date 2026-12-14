import { describe, expect, it } from 'vitest';
import { interruptedBlockLabel, interruptedIntegrationStatus, interruptedPlaceholderLabel } from './chatInterruption';
import en from '../i18n/locales/en-US/translation.json';
import pt from '../i18n/locales/pt-BR/translation.json';

const stopped = { done: true, generationInterrupted: true };
const media = ['stable_diffusion', 'music_generation', 'video_generation', 'model3d_generation'];
const selected = (native: string) => ({ composerIntegration: { native } });
const reload = (value: any) => JSON.parse(JSON.stringify(value));

describe('interrupted activities', () => {
	it('distinguishes an interrupted compaction from cancelling after it completed', () => {
		const started = { action: 'context_compaction', done: false };
		const ended = { ...started, done: true, hidden: true };
		const placeholder = (message: any) => interruptedPlaceholderLabel(message, interruptedIntegrationStatus(message));
		expect(placeholder({ ...stopped, statusHistory: [started] })).toBe('Compaction interrupted.');
		expect(placeholder(reload({ ...stopped, statusHistory: [started, { ...ended, interrupted: true }] }))).toBe('Compaction interrupted.');
		expect(placeholder({ ...stopped, statusHistory: [started, ended] })).toBe('Response interrupted.');
		expect(placeholder({ ...stopped, generationInterrupted: false, statusHistory: [started] })).toBeNull();
	});
	it('only uses the general interruption label for a stopped response with nothing to show', () => {
		const placeholder = (message: any) => interruptedPlaceholderLabel(message, interruptedIntegrationStatus(message));
		expect(placeholder({ ...stopped, content: '  \n' })).toBe('Response interrupted.');
		expect(placeholder({ ...stopped, content: 'Partial answer' })).toBeNull();
		expect(placeholder({ ...stopped, files: [{ id: 'result' }] })).toBeNull();
		expect(placeholder({ ...stopped, error: { content: 'failure' } })).toBeNull();
		expect(placeholder({ ...stopped, statusHistory: [{ action: 'web_search', done: false }] })).toBeNull();
		expect(pt['Compaction interrupted.']).toBe('Compactação interrompida.');
		expect(pt['Response interrupted.']).toBe('Resposta interrompida.');
	});
	it('reports a stopped correction before the first step and between completed steps', () => {
		const parent = { id: 'user-a', artifact_edit_owner: 'user-a', artifact_edit: { name: 'scene.html' } };
		const result = { action: 'artifact_edit', done: true, description: 'File edit interrupted.' };
		expect(interruptedIntegrationStatus(reload(stopped), reload(parent))).toEqual(result);
		const turn = { ...stopped, artifact_edit: true, statusHistory: [{ action: 'artifact_edit', done: true }] };
		expect(interruptedIntegrationStatus(reload(turn))).toEqual(result);
		expect(pt[result.description]).toBe('Edição interrompida.');
		expect(interruptedIntegrationStatus({ ...turn, files: [{ id: 'revision' }] })).toBeNull();
		expect(interruptedIntegrationStatus({ ...turn, generationInterrupted: false })).toBeNull();
		expect(interruptedIntegrationStatus(stopped, { ...parent, artifact_edit_owner: 'other' })).toBeNull();
	});
	it.each(media)('recognizes queued and active %s, but never a completed creation', action => {
		const turn = selected(action);
		expect(interruptedIntegrationStatus(reload(stopped), reload(turn))?.description).toBe('Criação interrompida.');
		expect(interruptedIntegrationStatus({ ...stopped, statusHistory: [{ action, done: false }] })?.action).toBe(action);
		expect(interruptedIntegrationStatus({ ...stopped, statusHistory: [{ action, done: true }] }, turn)).toBeNull();
	});
	it.each(['guided_learning', 'web_search', 'deep_search', 'file_generation'])('selection alone is not active: %s', action => {
		expect(interruptedIntegrationStatus(stopped, selected(action))).toBeNull();
	});
	it.each([
		['file_generation', false, 'Preparação interrompida.'],
		['web_search', false, 'Busca interrompida.'],
		['web_search', true, 'Pesquisa interrompida.'],
		['web_search_queries_generated', true, 'Pesquisa interrompida.']
	])('projects the active %s status (deep: %s)', (action, deep_search, description) => {
		const statusHistory = [{ action, deep_search, done: false }];
		const message = { ...stopped, statusHistory };
		expect(interruptedIntegrationStatus(reload(message))?.description).toBe(description);
		expect(interruptedIntegrationStatus({ ...message, error: { content: 'failure' } })).toBeNull();
		expect(interruptedIntegrationStatus({ statusHistory, done: true })).toBeNull();
		expect(interruptedIntegrationStatus({ ...message, statusHistory: [...statusHistory,
			{ action: action === 'web_search_queries_generated' ? 'web_search' : action, deep_search, done: true }] })).toBeNull();
	});
	it.each([false, true])('only marks an open reasoning block, lesson=%s', lesson => {
		const open = { type: 'reasoning', done: 'false' };
		expect(interruptedBlockLabel(open, true, lesson)).toBe(lesson ? 'Explicação interrompida.' : 'Raciocínio interrompido.');
		expect(interruptedBlockLabel(open, false, lesson)).toBeNull();
		expect(interruptedBlockLabel({ ...open, done: 'true' }, true, lesson)).toBeNull();
		expect(interruptedIntegrationStatus({ ...stopped, statusHistory: [{ action: 'guided_learning', done: false }] })).toBeNull();
	});
	it('labels native file and search calls only while open', () => {
		const call = { type: 'tool_calls', done: 'false', name: 'search_web' };
		expect(interruptedBlockLabel(call, true)).toBe('Busca interrompida.');
		expect(interruptedBlockLabel(call, true, false, true)).toBe('Pesquisa interrompida.');
		expect(interruptedBlockLabel({ ...call, name: 'create_downloadable_file' }, true)).toBe('Preparação interrompida.');
		expect(interruptedBlockLabel({ ...call, done: 'true' }, true)).toBeNull();
		expect(interruptedBlockLabel({ ...call, name: 'other' }, true)).toBeNull();
	});
	it.each([
		['Criação interrompida.', 'Creation interrupted.'], ['Preparação interrompida.', 'Preparation interrupted.'],
		['Explicação interrompida.', 'Explanation interrupted.'], ['Busca interrompida.', 'Search interrupted.'],
		['Pesquisa interrompida.', 'Research interrupted.'], ['Raciocínio interrompido.', 'Reasoning interrupted.']
	])('has exact Portuguese and English labels: %s', (key, value) => {
		expect(pt[key]).toBe(key);
		expect(en[key]).toBe(value);
	});
});
