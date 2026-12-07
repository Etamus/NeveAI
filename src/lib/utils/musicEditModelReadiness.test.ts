import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { resolve } from 'node:path';
import ts from 'typescript';
import { describe, expect, it, vi } from 'vitest';
import { getVideoGenerationFeatures } from './videoGeneration';
import { isProjectAgentTurn, replaySelection, snapshotRequestFeatures, validSelection } from './chatIntegration';
import { standaloneMedia } from './standaloneMedia';

function sourceFunction(file: string, name: string, prefix = false) {
	const source = Array.from(readFileSync(resolve(file), 'utf8').matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g), match => match[1]).join('\n');
	const tree = ts.createSourceFile(file + '.ts', source, ts.ScriptTarget.Latest, true);
	let arrow: ts.ArrowFunction | undefined;
	function visit(node: ts.Node) {
		if (ts.isVariableDeclaration(node) && node.name.getText(tree) === name && node.initializer && ts.isArrowFunction(node.initializer)) arrow = node.initializer;
		ts.forEachChild(node, visit);
	}
	visit(tree);
	if (!arrow || !ts.isBlock(arrow.body)) throw new Error('Missing source function: ' + name);
	if (!prefix) return arrow.getText(tree);
	const loop = arrow.body.statements.findIndex(ts.isForOfStatement);
	if (loop < 0) throw new Error('Missing response creation loop');
	return arrow.getText(tree).slice(0, arrow.body.getStart(tree) - arrow.getStart(tree)) + '{\n' +
		arrow.body.statements.slice(0, loop).map(node => node.getText(tree)).join('\n') + '\nreturn selectedModelIds;\n}';
}

function compile(source: string, globals: Record<string, unknown>) {
	const js = ts.transpile(`const action = ${source};`, {target: ts.ScriptTarget.ES2022});
	return runInNewContext(js + '\naction;', {structuredClone, getVideoGenerationFeatures, snapshotRequestFeatures, replaySelection,
		validSelection, isProjectAgentTurn, composerSelection: {native:null, tools:[]}, atSelectedModel: undefined, ...globals});
}

const sendSource = sourceFunction('src/lib/components/chat/Chat.svelte', 'sendMessage', true);
const editSource = sourceFunction('src/lib/components/chat/Messages.svelte', 'editMessage');

const chatPath = 'src/lib/components/chat/Chat.svelte';
const normalizers = Object.fromEntries(
	['normalizeLocalCacheType','normalizeLocalSpeculativeDecoding','normalizeLocalTokenPrediction']
		.map(name => [name, compile(sourceFunction(chatPath, name), {})])
);

describe('local profile sent to the backend', () => {
	it.each([['auto',0],[8192,8192]])('keeps context %s and the selected load preferences', async (context, expected) => {
		const profile = compile(sourceFunction(chatPath, 'localChatProfile'), {
			...normalizers,
			getLocalModelLoadPreferences: () => ({context, cache:'q8_0', prioritizeGpu:true, vision:'yes', speculative:'high', tokenPrediction:'on'}),
			localStorage:{token:'test'}, getMmProjFiles:async()=>['vision.gguf'], findMatchingMmproj:()=> 'vision.gguf',
			resolveLocalModelSelection: (id:string) => id==='local/qwen' ? {modelId:id,model:{llamacpp:{n_gpu_layers:32}}} : null
		});
		expect(await profile('local/qwen')).toEqual({n_ctx:expected, n_gpu_layers:32, cache_type:'q8_0',
			prioritize_gpu:true, mmproj_filename:'vision.gguf', speculative_decoding:'off', token_prediction:'on'});
		expect(await profile('remote')).toBeUndefined();
	});
});

function setup(features: Record<string, boolean>) {
	const history: any = {currentId: 'reply', messages: {
		original: {id: 'original', parentId: null, role: 'user', content: 'Original music request', childrenIds: ['reply']},
		reply: {id: 'reply', parentId: 'original', role: 'assistant', done: true, content: '', files: [{type: 'audio'}]}
	}};
	const sent = vi.fn();
	const send = compile(sendSource, {
		queueCheck: 0, chatNavigation: 0, history, $mobile: false, standaloneMedia,
		normalizeExclusiveFeatureToggles() {}, getFeatures: () => features,
		$chatId: 'local:music-edit-test', atSelectedModel: undefined, selectedModels: ['local/qwen']
	});
	const edit = compile(editSource, {
		selectedModels: ['local/qwen'], history, uuidv4: () => 'edited', tick: async () => {},
		sendMessage: async (...args: unknown[]) => {const ready = await send(...args); if (ready) sent(ready);},
		toast: {error: vi.fn()}, $i18n: {t: (value: string) => value}
	});
	return {edit, send, sent, history};
}


describe('edited branches use the selected runtime', () => {
	it('keeps a lesson guided', async () => {
		const test = setup({});
		test.history.messages.original.guided_learning = true;
		await test.edit('original', {content:'Nova pergunta',files:[]});
		expect(test.history.messages.edited.guided_learning).toBe(true);
		expect(test.sent).toHaveBeenCalledWith(['local/qwen']);
	});
	it('preserves attachments and does not overwrite the original music request', async () => {
		const test = setup({music_generation:true});
		const files = [{id:'lyrics',type:'file'}];
		await test.edit('original', {content:'Edited music request',files});
		expect(test.sent).toHaveBeenCalledWith(['local/qwen']);
		expect(test.history.messages.edited.files).toEqual(files);
		expect(test.history.messages.original.content).toBe('Original music request');
	});
	it('honors an explicitly selected planner', async () => {
		const test = setup({music_generation:true});
		expect(await test.send(test.history, 'original', {modelId:'local/other'})).toEqual(['local/other']);
	});
});
