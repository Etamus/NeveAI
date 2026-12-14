import { describe, expect, it } from 'vitest';
import { getConversationArtifacts } from './artifactResults';
import { artifactEditTarget, ownedArtifactEdit, validSelection, integrationSelection, projectAgentTargetsAllowed, replaySelection, snapshotRequestFeatures } from './chatIntegration';
import { interruptedIntegrationStatus } from './chatInterruption';
import { getIntegrationSuggestions } from './integrationSuggestions';
import { projectAgentOutput } from './projectAgentOutput';
import { mergeProjectSteps, splitCodingReviewStatuses, visibleProjectSteps } from './projectAgentSteps';

const local = { id: 'local/one', owned_by: 'llamacpp', connection_type: 'local' };
const preset = { ...local, id: 'preset', info: { base_model_id: local.id } };
const remote = { id: 'local/remote', owned_by: 'openai', info: { base_model_id: local.id } };
const terminal = { native: 'project_agent', tools: [] };
const none = integrationSelection({});

it('keeps a failed first edit above the new answer and its review after the answer', () => {
	const failed = {action:'artifact_edit', step:3, description:'Initial edit failed.', placement:'before_content'};
	const review = {action:'artifact_edit', step:4, description:'Reviewing the generated code.', placement:'after_content'};
	const checked = {...review, step:5, description:'The browser check passed.'};
	expect(splitCodingReviewStatuses(mergeProjectSteps([failed], [review, checked]))).toEqual({before:[failed], after:[review, checked]});
	expect(splitCodingReviewStatuses([{...review, placement:undefined}, {...checked, placement:undefined}]).after).toHaveLength(2);
});

describe('Terminal', () => {
	it('collapses historical edit retry suffixes without modifying stored events', () => {
		const steps = [1,2,3].map(i=>({action:'artifact_edit',step:i,done:true,description:`Preparando as alterações solicitadas (tentativa ${i}/3).`}));
		expect(visibleProjectSteps(steps,s=>s)).toEqual([{description:'Preparando as alterações solicitadas.',active:false}]);
		expect(steps[2].description).toContain('3/3');
	});
	it('requires every effective target to be a catalogued local llama.cpp runtime', () => {
		const catalog = [local, preset, remote];
		expect(projectAgentTargetsAllowed([local.id, preset.id], catalog)).toBe(true);
		for (const ids of [[], [''], ['missing'], [remote.id], [local.id, remote.id]]) {
			expect(projectAgentTargetsAllowed(ids, catalog)).toBe(false);
		}
		for (const entry of [{ ...local, direct: true }, { ...local, connection_type: 'external' },
			{ ...local, external: true }, { ...preset, info: { base_model_id: 'remote/base' } }]) {
			expect(projectAgentTargetsAllowed([entry.id], [entry])).toBe(false);
		}
	});

	it('never restores an engine from legacy preferences, queue features, steps, or suggestions', () => {
		for (const flag of ['project_agent', 'artifact_edit']) {
			expect(validSelection({native:flag,tools:[]})).toBe(false);
			expect(integrationSelection({[flag]:true})).toEqual(none);
			expect(snapshotRequestFeatures({[flag]:true, web_search:true})).toEqual({web_search:true});
			expect(getIntegrationSuggestions([flag])).not.toContain(flag);
		}
		expect(replaySelection({composerIntegration:terminal},none)).toEqual(none);
		expect(replaySelection({},none,{statusHistory:[{action:'project_agent'}]})).toEqual(none);
	});

	it('only the owning user message can supply the repeatable edit target', () => {
		const target = {name:'board.html', source:'<p>score</p>', language:'html', message_id:'artifact'};
		const parent = {role:'user', id:'edit', artifact_edit_owner:'edit', artifact_edit:target};
		expect(ownedArtifactEdit(parent)).toEqual(target);
		for (const other of [{...parent,id:'branch'},{...parent,role:'assistant'},{...parent,artifact_edit_owner:null},
			{parentId:'edit'}, {role:'user',artifact_edit:true}]) expect(ownedArtifactEdit(other)).toBeUndefined();
	});

	it('reads legacy creation metadata without restoring browser telemetry', () => {
		const create = {name:'index.html', source:'', message_id:'new', workbench:true, mode:'create', instruction:'Make a web game'};
		expect(artifactEditTarget(create)).toMatchObject(create);
		expect(artifactEditTarget({...create,workbench:false})).toBeUndefined();
		expect(artifactEditTarget({...create,source:'<p>Overwrite</p>'})).toBeUndefined();
		const repair = {name:'index.html',source:'<p>Test</p>',message_id:'existing',replay:[
			{action:'click',selector:'#play',value:'do not save'},
			{action:'escape',selector:'body'}
		]};
		expect(artifactEditTarget(repair)).not.toHaveProperty('replay');
		expect(artifactEditTarget({...repair,workbench:true})).not.toHaveProperty('replay');
		expect(artifactEditTarget({...repair,workbench:true,replay:[{action:'fill',selector:'input'}]})).not.toHaveProperty('replay');
	});

	it('retains distinct steps with repeated text across snapshots and interruptions', () => {
		const steps = [1, 2, 3].map(step => ({ action: 'project_agent', description: 'Checking', step, done: step === 3 }));
		expect(mergeProjectSteps(steps.slice(0, 2), steps.slice(1))).toEqual(steps);
		const stopped = { done: true, generationInterrupted: true };
		expect(interruptedIntegrationStatus({ ...stopped, statusHistory: steps.slice(0, 2) })?.description).toBe('Project interrupted.');
		expect(interruptedIntegrationStatus({ ...stopped, statusHistory: steps })).toBeNull();
	});

	it('shows each Terminal label once per response, including nonadjacent numbered legacy events', () => {
		const action = 'project_agent';
		const history = [
			{ action, step: 2, description: 'Read: lib2.js' },
			{ action, step: 1, description: '1. Checking' },
			{ action: 'other', description: 'Unrelated' },
			{ action, description: 'Hidden', hidden: true },
			{ action, description: '3) Verificando' }
		];
		const translate = (s: string) => s === 'Checking' ? 'Verificando' : s;
		expect(visibleProjectSteps(history, translate)).toEqual([
			{ description: 'Verificando', active: true }, { description: 'Read: lib2.js', active: false }
		]);
		expect(visibleProjectSteps([{ action, description: 'Verificando', done: true }], translate)).toEqual([
			{ description: 'Verificando', active: false }
		]);
	});

	it('drops decorative prefixes before and after translation without stripping numbers in labels', () => {
		const history = ['\u2022 1. Checking', '(2) \u25cf Checking', '- 3D preview', 'Read: lib2.js', '* ']
			.map(description => ({action:'project_agent', description, done:true}));
		expect(visibleProjectSteps(history, s => s === 'Checking' ? '\u2713 Verificando' : s)
			.map(s => s.description)).toEqual(['Verificando', '3D preview', 'Read: lib2.js']);
	});

	it('activates only same-origin downloads and static preview files outside code', () => {
		const id = '32c08d28-0112-42e4-9f56-8140f3aa8477';
		const path = '/api/v1/files/' + id + '/content';
		const source = ['Checks completed.', '    ["<html></html>"]', '[project.zip](' + path + ')',
			'[evil](https://example.invalid' + path + ')', '![inline](' + path + ')', '![remote](https://example.invalid' + path + ')', '[bad](' + path + '?raw)',
			'```md\n[not a download](' + path + ')\n```'].join('\n\n');
		const { parts, archive } = projectAgentOutput(source);
		expect(archive).toMatchObject({ id, url: path, name: 'project.zip', generated: true });
		expect(parts.filter(part => part.fileId)).toEqual([]);
		expect(parts.map(part => part.text).join('')).not.toContain('project.zip');
		expect(parts.filter(part => part.previewId)).toEqual([{ text: 'inline', previewId: id }]);
		expect(parts.map(part => part.text).join('')).toContain('["<html></html>"]');
	});

	it('removes a standalone legacy ZIP label without rewriting prose or code examples', () => {
		const prose = 'Open project.zip after downloading.';
		const code = '\`\`\`txt\nproject.zip\n\`\`\`';
		const { parts, archive } = projectAgentOutput([prose, 'project.zip', code].join('\n\n'));
		expect(parts.map(part => part.text).join('').trim().split(/\n{2,}/)).toEqual([prose, code]);
		expect(archive).toBeUndefined();
	});

	it('never hands Terminal code to the normal preview, even for live, cached or manually opened artifacts', () => {
		const content = '```html\n<h1>Example</h1>\n```';
		const history = { currentId: 'a', messages: {
			u: { id: 'u', role: 'user', parentId: null, composerIntegration: none },
			a: { id: 'a', role: 'assistant', parentId: 'u', done: true, content }
		} };
		const [ordinary] = getConversationArtifacts(history);
		expect(ordinary).toBeDefined();
		history.messages.u.composerIntegration = terminal;
		for (const done of [true, false]) {
			history.messages.a.done = done;
			expect(getConversationArtifacts(history, [ordinary], ordinary.id, true)).toEqual([]);
		}
	});
});
