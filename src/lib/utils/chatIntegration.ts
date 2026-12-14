import { normalizeLearningRequestFeatures } from './guidedLearning';
import { explicitEditFilename, type ArtifactEditTarget } from './artifactEditRequest';
import { snapshotVideoRequestFeatures } from './videoGeneration';

const integrations = [
	'deep_search', 'web_search', 'guided_learning', 'file_generation',
	'stable_diffusion', 'music_generation', 'video_generation', 'model3d_generation'
] as const;

export type ChatIntegrationId = typeof integrations[number];
export type IntegrationSelection = { native: ChatIntegrationId | null; tools: string[] };

export function integrationSelection(flags: Record<string, unknown>, tools: string[] = []): IntegrationSelection {
	const native = integrations.find((id) => flags[id] === true) ?? null;
	return { native, tools: native ? [] : tools.slice(-1) };
}

export function validSelection(value: any): value is IntegrationSelection {
	return !!value && (value.native === null || integrations.includes(value.native)) &&
		Array.isArray(value.tools) && value.tools.length <= 1 && value.tools.every((id: unknown) => typeof id === 'string') &&
		(!value.native || !value.tools.length);
}

export function isProjectAgentTurn(parent: any, reply?: any): boolean {
	return parent?.composerIntegration?.native === 'project_agent' || reply?.project_agent === true ||
		reply?.statusHistory?.some((status: any) => status?.action === 'project_agent') === true;
}

export function replaySelection(message: any, composer: IntegrationSelection, reply?: any): IntegrationSelection {
	if (isProjectAgentTurn(message, reply)) return { native: null, tools: [] };
	if (validSelection(message?.composerIntegration)) return message.composerIntegration;
	return validSelection(composer) ? composer : { native: null, tools: [] };
}

export function artifactEditTarget(value: any): ArtifactEditTarget | undefined {
	if (typeof value?.name !== 'string' || !value.name.trim() || typeof value.source !== 'string' ||
		typeof value.message_id !== 'string' || !value.message_id.trim() ||
		(value.language !== undefined && typeof value.language !== 'string')) return;
	const workbench = value.workbench === true ? {workbench:true as const} : {};
	if (value.mode === 'create') {
		if (!workbench.workbench || value.source !== '' || value.name !== 'index.html' ||
			typeof value.instruction !== 'string' || !value.instruction.trim()) return;
		return { name:'index.html', source:'', message_id:value.message_id, mode:'create', instruction:value.instruction,
			workbench:true, language:'html' };
	}
	if (value.mode !== undefined || value.instruction !== undefined) {
		if (value.mode !== 'edit' || !explicitEditFilename(value.name) ||
			typeof value.instruction !== 'string' || !value.instruction.trim()) return;
		return { name:value.name, source:value.source, message_id:value.message_id, mode:'edit',
			instruction:value.instruction, ...workbench, ...(value.language !== undefined ? {language:value.language} : {}) };
	}
	return { name: value.name, source: value.source, message_id: value.message_id, ...workbench,
		...(value.language !== undefined ? { language: value.language } : {}) };
}

export function ownedArtifactEdit(parent: any) {
	if (!parent?.id || parent.role !== 'user' || parent.artifact_edit_owner !== parent.id) return;
	return artifactEditTarget(parent.artifact_edit);
}

export function snapshotRequestFeatures(features: Record<string, any>, mobile = false, native?: ChatIntegrationId | null): Record<string, any> {
	// Stored preferences and queued feature flags cannot authorize an edit.
	const { project_agent, artifact_edit, ...normal } = features;
	return normalizeLearningRequestFeatures(snapshotVideoRequestFeatures(normal, mobile));
}

type ChatModel = { id: string; owned_by?: string; info?: { base_model_id?: string | null } };

export function localChatModelId(model?: ChatModel): string | null {
	if (model?.owned_by === 'llamacpp') return model.id;
	const base = model?.info?.base_model_id;
	return typeof base === 'string' && base.startsWith('local/') ? base : null;
}

type ProjectModel = ChatModel & { direct?: boolean; external?: boolean; connection_type?: string };

export function projectAgentTargetsAllowed(ids: string[], catalog: ProjectModel[]): boolean {
	return ids.length > 0 && ids.every(id => {
		const model = catalog.find(item => item.id === id);
		return !!model && model.owned_by === 'llamacpp' && !model.direct && !model.external &&
			(!model.connection_type || model.connection_type === 'local') &&
			(model.info?.base_model_id || id).startsWith('local/');
	});
}

type QueueEntry = { features?: Record<string, unknown> | null; selection?: IntegrationSelection };

export function nextQueueBatch<T extends QueueEntry>(queue: T[]): T[] {
	if (!queue.length) return [];
	const signature = (item: T) => JSON.stringify([item.selection, item.features]);
	const first = signature(queue[0]);
	const boundary = queue.findIndex(item => signature(item) !== first);
	return boundary === -1 ? queue.slice() : queue.slice(0, boundary);
}

export function lastTurnSelection(history: any): IntegrationSelection | undefined {
	const tip = history?.messages?.[history.currentId];
	const user = tip?.role === 'assistant' ? history.messages[tip.parentId] : tip;
	if (user?.role !== 'user') return;
	if (validSelection(user.composerIntegration)) return user.composerIntegration;
	// Older chats recorded features on media requests and on the assistant's status events.
	const flags = { ...user.standalone_media_features, ...user.video_generation_features, guided_learning: user.guided_learning };
	for (const status of tip?.statusHistory ?? []) {
		if (status?.deep_search === true) flags.deep_search = true;
		if (status?.deep_search === true) flags.deep_search = true;
		if (integrations.includes(status?.action)) flags[status.action] = true;
		else if (status?.action === 'web_search_queries_generated') flags.web_search = true;
		else if (status?.action?.startsWith('deep_search_')) flags.deep_search = true;
	}
	const selection = integrationSelection(flags);
	return selection.native ? selection : undefined;
}
