import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import ts from 'typescript';
import { expect, it, vi } from 'vitest';
import { editInstructionTooLong } from '../../utils/artifactEditRequest';

function handlers(component: string, names: string[]) {
	const src=readFileSync('src/lib/components/chat/'+component+'.svelte','utf8').match(/<script lang="ts">([\s\S]*?)<\/script>/)![1];
	const ast=ts.createSourceFile('composer.ts',src,ts.ScriptTarget.Latest,true);
	const code=ast.statements.filter(s=>ts.isVariableStatement(s)?s.declarationList.declarations.some(d=>names.includes(d.name.getText(ast))):
		ts.isFunctionDeclaration(s) && s.name && names.includes(s.name.text)).map(s=>s.getText(ast)).join('\n');
	return ts.transpile(code,{target:ts.ScriptTarget.ES2022})+';({'+names.join(',')+'})';
}
const chat=handlers('Chat',['submitComposerPrompt']);
const lifecycle=handlers('Chat',['submitPromptInternal','saveDraft','flushDraft','clearDraft','restoreComposerDraft']);

const text='An ordinary request.\n\nWith another paragraph.';
function fixture() {
	const c:any={$chatId:'chat',chatNavigation:1,prompt:text,history:{currentId:'board'},stagedEdit:null,
		taskIds:null,messageQueue:[],hasPendingPeer:()=>false,files:[],selectedToolIds:[],$selectedTerminalId:null,
		composerSelection:{native:null},messageInput:{setText:vi.fn()},tick:async()=>{},document:{getElementById:()=>null},$i18n:{t:(s:string)=>s}};
	return {h:runInNewContext(chat,c),c};
}

// Use the real admission, history mutation, and session draft handlers; stub only their dependencies.
function withAdmission(c:any) {
	const storage=new Map<string,string>();
	Object.assign(c,{
		normalizeExclusiveFeatureToggles:()=>{},snapshotRequestFeatures:(v:any)=>v,getFeatures:()=>({}),
		$mobile:false,checkProjectTargets:()=>true,atSelectedModel:null,selectedModels:['local'],$models:[{id:'local'}],
		$modelAvailability:{},$config:{},$settings:{},standaloneMedia:()=>false,firstTarget:()=>'local',prepareUserMessageImageLayout:async()=>{},
		chatFiles:[],uniqueChatAttachments:(v:any)=>v,structuredClone,uuidv4:()=>'user-turn',
		createMessagesList:(h:any,id:string)=>id==='board'?[h.messages.board]:[h.messages.board,h.messages[id]],
		sendMessage:vi.fn(async()=>true),MAX_DRAFT_LENGTH:5000,saveDraftTimeout:null,pendingDraft:null,
		setTimeout,clearTimeout,sessionStorage:{setItem:(k:string,v:string)=>storage.set(k,v),
			getItem:(k:string)=>storage.get(k)??null,removeItem:(k:string)=>storage.delete(k)},
		$temporaryChatEnabled:false
	});
	c.history.messages={board:{id:'board',content:'Original',childrenIds:[]}};
	const h=runInNewContext(lifecycle,c);
	c.clearDraft=h.clearDraft;c.submitPrompt=h.submitPromptInternal;
	return h;
}

it.each([false,true])('does not restore the previous ordinary prompt after navigation (queued: %s)',async queued=>{
	const {h,c}=fixture();const admission=withAdmission(c);
	await admission.saveDraft({prompt:text});admission.flushDraft();
	await admission.saveDraft({prompt:text},'chat');admission.flushDraft();
	await admission.saveDraft({prompt:'debounced'},'chat');
	if(queued)c.taskIds=['running'];
	await h.submitComposerPrompt({detail:text});
	expect(queued?c.messageQueue[0].prompt:c.history.messages['user-turn'].content).toBe(text.replaceAll('\n\n','\n'));
	admission.flushDraft();
	c.messageInput.setText.mockClear();
	for(const key of ['chat-input','chat-input-chat']){
		expect(c.sessionStorage.getItem(key)).toBeNull();
		admission.restoreComposerDraft(c.sessionStorage.getItem(key));
	}
	expect(c.messageInput.setText).not.toHaveBeenCalled();
});

it('consumes the card only on admission, without normalizing the instruction or queuing an edit',async()=>{
	const {h,c}=fixture();withAdmission(c);
	const target={message_id:'board',name:'App.tsx',source:'export default () => null',language:'tsx'};
	const staged=c.stagedEdit={tip:'board',owner:'chat',target};
	Object.assign(c,{composerSelection:{native:null,tools:[]},editBusy:()=>!!c.taskIds?.length,editInstructionTooLong,toast:{error:vi.fn()},
		leavingChatPage:()=>false,cancelCardEdit:()=>{c.stagedEdit=null;}});
	c.taskIds=['busy'];
	await h.submitComposerPrompt({detail:text});
	expect(c.messageQueue).toEqual([]);expect(c.stagedEdit).toBe(staged);
	c.taskIds=null;
	await h.submitComposerPrompt({detail:'  '});
	await h.submitComposerPrompt({detail:'á'.repeat(8193)});
	expect(c.stagedEdit).toBe(staged);expect(c.sendMessage).not.toHaveBeenCalled();
	await h.submitComposerPrompt({detail:text});
	const turn=c.history.messages['user-turn'];
	expect(turn.content).toBe(text);
	expect(turn.artifact_edit).toEqual({...target,mode:'edit',instruction:text});
	expect(turn.artifact_edit_owner).toBe(turn.id);
	expect(c.stagedEdit).toBeNull();expect(c.prompt).toBe('');
});
