import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import ts from 'typescript';
import { afterEach, expect, it, vi } from 'vitest';
import { applyChatReceipt, pendingChatWrite, saveChatSnapshot } from './snapshot';
import { editPreviewContext } from '../../utils/artifactResults';
import { artifactEditTarget, ownedArtifactEdit, projectAgentLocalOnly, projectAgentTargetsAllowed, replaySelection, snapshotRequestFeatures } from '../../utils/chatIntegration';

vi.mock('$lib/constants', () => ({ NEVEAI_API_BASE_URL: '/api/v1' }));
vi.mock('$lib/utils', () => ({ getTimeRange: () => 'Today' }));
afterEach(() => { vi.unstubAllGlobals(); });

// Exercise the production Svelte handlers with controllable I/O, without mounting the composer.
const source = readFileSync('src/lib/components/chat/Chat.svelte', 'utf8').match(/<script lang="ts">([\s\S]*?)<\/script>/)![1];
const ast = ts.createSourceFile('chat.ts', source, ts.ScriptTarget.Latest, true);
const names = new Set(['sendMessage', 'checkProjectTargets', 'leavingChatPage', 'persistSnapshot', 'initChatHandler', 'creatingChats',
	'saveChatHandler', 'getMessageTextForTitle', 'getPastedTextTitle', 'getInitialChatTitle']);
const handlers = ts.transpile(ast.statements.filter(s => ts.isVariableStatement(s) &&
	s.declarationList.declarations.some(d => names.has(d.name.getText(ast)))).map(s => s.getText(ast)).join('\n'),
	{ target: ts.ScriptTarget.ES2022 });
const receipt = (id: string) => Response.json({
	id, title: 'hello', created_at: 1, updated_at: 2, archived: false, pinned: false, folder_id: null
});
function setup(id: string, temporary = false) {
	let resolve!: (response: Response) => void;
	const post = vi.fn((_url: string, _opts: RequestInit) => new Promise<Response>(r => { resolve = r; }));
	vi.stubGlobal('fetch', post);
	let serial = 0;
	const infer = vi.fn(), replaceState = vi.fn(), error = vi.fn();
	const c: any = {
		history: { currentId: 'u', messages: {
			u: { id: 'u', role: 'user', content: 'hello', parentId: null, childrenIds: ['other'] },
			other: { id: 'other', role: 'assistant', content: 'other branch', parentId: 'u', childrenIds: [] }
		} },
		$chatId: id, $temporaryChatEnabled: temporary, chatNavigation: 1, $navigating: null,
		$user: { id: 'owner' }, $settings: { system: 'system' }, params: { param: 1 }, $socket: { id: 'socket' },
		$chats: [], $currentChatPage: 2, $selectedFolder: null, selectedModels: ['m', 'n'],
		$models: [{ id: 'm' }, { id: 'n' }], $mobile: false, queueCheck: 0, atSelectedModel: undefined,
		chatFiles: [{ id: 'file' }], localStorage: { token: 'token' }, applyChatReceipt, pendingChatWrite, saveChatSnapshot,
		window: { location: { pathname: id ? '/c/' + id : '/' }, history: { state: { router: 1 }, replaceState } },
		tick: async () => {}, structuredClone, uuidv4: () => 'reply' + (++serial),
		getChatEventEmitter: async () => null, sendMessageSocket: infer,
		toast: { error }, $i18n: { t: (s: string) => s }, console: { log() {}, warn() {}, error() {} },
		normalizeExclusiveFeatureToggles() {}, snapshotRequestFeatures, getFeatures: () => ({}), standaloneMedia: () => null,
		replaySelection, ownedArtifactEdit, projectAgentLocalOnly, projectAgentTargetsAllowed, composerSelection: {native:null, tools:[]},
		saveSessionSelectedModels() {}, recordIntegrationUse() {}, primeGeneratingMessageAnchor() {},
		anchorGeneratingMessageTop: async () => {}, USER_MESSAGE_ANCHOR_TOP_OFFSET_PX: 0,
		releaseGeneratingMessageAnchor() {},
		createMessagesList: (h, tip) => {
			const messages = [];
			for (let m = h.messages[tip]; m; m = h.messages[m.parentId]) messages.unshift(m);
			return messages;
		}
	};
	c.chatId = { set: (value: string) => { c.$chatId = value; } };
	c.chats = { set: (value: any) => { c.$chats = value; } };
	c.selectedFolder = { set: (value: any) => { c.$selectedFolder = value; } };
	const actions = runInNewContext(handlers + '\n;({ sendMessage, saveChatHandler });', c);
	const send = () => actions.sendMessage(c.history, 'u');
	const save = () => actions.saveChatHandler(c.$chatId, c.history);
	const posted = async (count = 1) => {
		await vi.waitFor(() => expect(post).toHaveBeenCalledTimes(count));
		const [url, opts] = post.mock.calls[count - 1];
		return { url, ...JSON.parse(String(opts.body)) };
	};
	return { c, post, posted, send, save, finish: (r: Response) => resolve(r), infer, replaceState, error };
}

it.each(['', 'existing'])('keeps the saved integration across an asynchronous save, even after the chip changes: %s', async id => {
	const h = setup(id);
	h.c.history.messages.u.composerIntegration = { native: 'web_search', tools: [] };
	h.c.getFeatures = native => ({ [native]: true });
	const sent = h.send();
	const body = await h.posted();
	expect(body.chat.history.messages.u.composerIntegration.native).toBe('web_search');
	h.c.composerSelection = { native: 'file_generation', tools: [] };
	h.finish(receipt(id || 'created'));
	await sent;
	expect(h.infer.mock.calls[0][5]).toEqual({ web_search: true });
});

it('refuses a mixed historical Terminal batch before persistence or inference', async () => {
	const h = setup('existing');
	h.c.history.messages.u.composerIntegration = { native: 'project_agent', tools: [] };
	h.c.selectedModels = ['local/one', 'remote'];
	h.c.$models = [{ id: 'local/one', owned_by: 'llamacpp' }, { id: 'remote', owned_by: 'openai' }];
	h.c.composerSelection = { native: 'web_search', tools: [] };
	await h.send();
	expect(h.error).toHaveBeenCalledWith('Select a file to edit.');
	expect(h.post).not.toHaveBeenCalled();
	expect(h.infer).not.toHaveBeenCalled();
	expect(h.c.history.currentId).toBe('u');
});

it('persists the normal branch but sends only the explicit edit parent to inference', async () => {
	const h=setup('existing'), c=h.c;
	const target={message_id:'game',name:'game.html',source:'<p>Game</p>'};
	c.history.messages.game={id:'game',role:'assistant',content:'old game transcript',parentId:null,childrenIds:['u']};
	Object.assign(c.history.messages.u,{parentId:'game',artifact_edit_owner:'u',artifact_edit:target});
	c.selectedModels=['local/one'];c.$models=[{id:'local/one',owned_by:'llamacpp'}];
	c.composerSelection={native:'web_search',tools:[]};
	const sent=h.send(), body=await h.posted();
	expect(body.chat.history.messages.game.content).toBe('old game transcript');
	expect(body.chat.history.messages.u.artifact_edit).toEqual(target);
	h.finish(receipt('existing'));await sent;
	expect(h.infer.mock.calls[0][1].map(m=>m.id)).toEqual(['u']);
	expect(h.infer.mock.calls[0][5]).toEqual({artifact_edit:true});
});

it.each(['existing','local:socket'])('accepts an explicit edit only from the current branch and never queues it: %s', id => {
	const {c}=setup(id);
	const submit=vi.fn();
	Object.assign(c,{artifactEditTarget,submitPrompt:submit,hasPendingPeer:()=>false,leavingChatPage:()=>false,
		loading:false,installingHistory:false,submittingPrompt:false,taskIds:null,messageQueue:[],$activeChatIds:new Set()});
	const decl=ast.statements.find(s=>ts.isVariableStatement(s) && s.declarationList.declarations[0].name.getText(ast)==='onArtifactEdit')!;
	const fire=runInNewContext(ts.transpile(decl.getText(ast),{target:ts.ScriptTarget.ES2022})+'; onArtifactEdit',c);
	const target={name:'demo.html',message_id:'other',source:'<p>Ready</p>'};
	const event={detail:{prompt:'Fix the preview.',target}};
	fire(event);expect(submit).not.toHaveBeenCalled(); // A sibling exists but is not the displayed branch.
	c.history.currentId='other';c.taskIds=['running'];fire(event);expect(submit).not.toHaveBeenCalled();
	c.taskIds=null;fire(event);expect(submit).toHaveBeenCalledTimes(1);
	const [visible,options]=submit.mock.calls[0];
	expect(visible).toBe(event.detail.prompt);expect(options.artifactEdit).toEqual(target);
	expect(options.selection).toEqual({native:null,tools:[]});expect(options.onAccepted()).toBe(true);
	c.history.currentId='u';expect(options.onAccepted()).toBe(false);
});

it.each([false,true])('serializes only the exact instruction and selected source, even on replay (explicit: %s)', async explicit => {
	const {c}=setup('existing');
	const target={message_id:'game',name:'demo.html',source:'<!doctype html><title>Chosen file</title>',
		...(explicit ? {mode:'edit',instruction:'Fix <$literal> in the label.'} : {})};
	const user={id:'u',role:'user',content:'Fix <$literal> in the label.',artifact_edit_owner:'u',artifact_edit:target};
	const model={id:'local/one',owned_by:'llamacpp'};
	const post=vi.fn(async (_token:string, _body:object)=>null);
	Object.assign(c,{editPreviewContext,resolveLocalModelSelection:()=>null,getUsageContextWindow:()=>null,
		checkProjectTargets:()=>true,waitForChatSocketReady:async()=>'socket',uniqueChatAttachments:(v:any)=>v,
		anchoredGeneratingMessageId:'r',eventTarget:{dispatchEvent(){}},CustomEvent,
		awaitingTaskId:new Map(),scheduleScrollStateUpdate(){},localChatProfile:()=>({}),NEVEAI_BASE_URL:'',
		$settings:{system:'secret-system',params:{system:'secret-system'}},params:{system:'secret-preset'},
		$selectedTerminalId:'external-terminal',chatFiles:[{id:'secret-file'}],$models:[model],
		$toolServers:[],$terminalServers:[{url:'secret-url'}],$i18n:{language:'en',t:(s:string)=>s},
		standaloneMedia:()=>null,generateOpenAIChatCompletion:post,composerSelection:{native:null,tools:['external']},
		$user:{},selectedModels:[model.id],getFeatures:()=>({web_search:true}),$mobile:false});
	c.history.messages.u=user;c.history.messages.r={id:'r',parentId:'u',done:false};
	const decl=ast.statements.find(s=>ts.isVariableStatement(s) && s.declarationList.declarations[0].name.getText(ast)==='sendMessageSocket')!;
	const send=runInNewContext(ts.transpile(decl.getText(ast),{target:ts.ScriptTarget.ES2022})+'; sendMessageSocket',c);
	await send(model,[{role:'assistant',content:'secret-old-game',files:[{id:'secret-file'}]},user],
		c.history,'r','existing',{web_search:true,project_agent:true},true);
	expect(post).toHaveBeenCalledTimes(1);
	const body=JSON.parse(JSON.stringify(post.mock.calls[0][1]));
	expect(body.messages).toEqual([{role:'user',content:user.content}]);
	expect(body.features).toEqual({artifact_edit:true});expect(body.artifact_edit).toEqual(target);
	expect(body.parent_id).toBe('u');expect(body.parent_message).toEqual({role:'user',id:'u',content:user.content});
	for(const key of ['files','terminal_id','tool_ids','skill_ids','continue_response','continuation_content']) expect(body).not.toHaveProperty(key);
	expect(body.tool_servers).toEqual([]);expect(JSON.stringify(body)).not.toContain('secret-');
	expect(JSON.stringify(body).split(target.source)).toHaveLength(2);
});

it.each(['', 'existing'])('persists both placeholders once, before inference, without a list GET (id=%s)', async id => {
	const h = setup(id);
	const sent = h.send();
	const body = await h.posted();
	expect(body.url).toBe('/api/v1/chats/' + (id || 'new') + '/snapshot');
	expect(body.chat).not.toHaveProperty('messages');
	expect(body.chat.files).toEqual([{ id: 'file' }]);
	expect(body.chat.history.messages.u.childrenIds).toEqual(['other', 'reply1', 'reply2']);
	expect(body.chat.history.currentId).toBe('reply2');
	expect(body.chat.history.messages.reply2).not.toHaveProperty('features');
	if (!id) expect(body.chat).toMatchObject({ title: 'hello', system: 'system', tags: [] });
	expect(h.infer).not.toHaveBeenCalled();
	h.finish(receipt(id || 'created'));
	await sent;
	expect(h.post).toHaveBeenCalledTimes(1);
	expect(h.c.$currentChatPage).toBe(2);
	expect(h.c.$chats.map(row => row.id)).toEqual([id || 'created']);
	expect(h.infer.mock.calls.map(([, branch, , reply, owner]) => [branch.map(m => m.id), reply, owner]))
		.toEqual(['reply1', 'reply2'].map(r => [['u', r], r, id || 'created']));
	if (!id) expect(h.replaceState).toHaveBeenCalledWith({ router: 1 }, '', '/c/created');
	else expect(h.replaceState).not.toHaveBeenCalled();
});

it.each(['new', 'existing', 'return', 'departing'])('a late save cannot navigate or send into a different view: %s', async mode => {
	const h = setup(mode === 'new' || mode === 'departing' ? '' : 'A');
	const sent = h.send();
	await h.posted();
	if (mode === 'departing') h.c.$navigating = { to: { url: new URL('http://offline/c/B') } };
	else {
		h.c.chatNavigation += 2;
		h.c.$chatId = mode === 'return' ? 'A' : 'B';
		h.c.history = { currentId: null, messages: {} };
	}
	h.finish(receipt('A'));
	await sent;
	expect(h.c.$chatId).toBe(mode === 'departing' ? '' : mode === 'return' ? 'A' : 'B');
	expect(h.infer).not.toHaveBeenCalled();
	expect(h.replaceState).not.toHaveBeenCalled();
	expect(h.error).not.toHaveBeenCalled();
});

it('an edit during creation waits for its ID, freezes the branch, and never creates twice', async () => {
	const h = setup('');
	const create = h.save();
	await h.posted();
	h.c.history.currentId = 'other';
	const edit = h.save();
	h.c.history.currentId = 'u';
	h.finish(receipt('A'));
	const body = await h.posted(2);
	expect(body.url).toBe('/api/v1/chats/A/snapshot');
	expect(body.chat.history.currentId).toBe('other');
	h.finish(receipt('A'));
	expect(await Promise.all([create, edit])).toEqual(['A', 'A']);
	expect(h.replaceState).toHaveBeenCalledTimes(1);
});

it.each(['', 'A'])('a branch save queued before inference cannot land after the stream starts: %s', async id => {
	const h = setup(id);
	const sent = h.send();
	await h.posted();
	h.c.history.currentId = 'other';
	const edit = h.save();
	h.finish(receipt('A'));
	const second = await h.posted(2);
	expect(second.url).toBe('/api/v1/chats/A/snapshot');
	expect(second.chat.history.currentId).toBe('other');
	expect(h.infer).not.toHaveBeenCalled();
	h.finish(receipt('A'));
	await Promise.all([sent, edit]);
	expect(h.infer).toHaveBeenCalledTimes(2);
});

it.each(['', 'A'])('failed persistence leaves the turn available for retry and never starts inference: %s', async id => {
	const h = setup(id);
	const sent = h.send();
	await h.posted();
	h.finish(Response.json({ detail: 'disk full' }, { status: 500 }));
	await sent;
	expect(h.post).toHaveBeenCalledTimes(1);
	expect(h.error).toHaveBeenCalledOnce();
	expect(h.infer).not.toHaveBeenCalled();
	expect(h.replaceState).not.toHaveBeenCalled();
	expect(h.c.$chats).toEqual([]);
	expect(h.c.history.messages.reply1).toMatchObject({ done: true, error: { content: 'Failed to save conversation' } });
	expect(h.c.history.messages.other.content).toBe('other branch');
	const retry = h.send();
	await h.posted(2);
	h.finish(receipt(id || 'created'));
	await retry;
	expect(h.infer).toHaveBeenCalledTimes(2);
});

it('a sidebar render failure does not reinterpret a committed save as failed', async () => {
	const h = setup('A');
	h.c.chats.set = () => { throw new Error('sidebar unavailable'); };
	const sent = h.send();
	await h.posted();
	h.finish(receipt('A'));
	await sent;
	expect(h.post).toHaveBeenCalledOnce();
	expect(h.infer).toHaveBeenCalledTimes(2);
	expect(h.error).not.toHaveBeenCalled();
});

it('temporary sends keep the socket-local ID and never issue a persistent write', async () => {
	const h = setup('', true);
	await h.send();
	expect(h.post).not.toHaveBeenCalled();
	expect(h.replaceState).not.toHaveBeenCalled();
	expect(h.c.$chatId).toBe('local:socket');
	expect(h.infer.mock.calls.every(call => call[4] === 'local:socket')).toBe(true);
	expect(h.infer).toHaveBeenCalledTimes(2);
});
