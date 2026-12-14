const labels = {
	artifact_edit: 'File edit interrupted.',
	project_agent: 'Project interrupted.',
	stable_diffusion: 'Criação interrompida.',
	video_generation: 'Criação interrompida.',
	music_generation: 'Criação interrompida.',
	model3d_generation: 'Criação interrompida.',
	file_generation: 'Preparação interrompida.',
	guided_learning: 'Explicação interrompida.',
	web_search: 'Busca interrompida.',
	deep_search: 'Pesquisa interrompida.',
	context_compaction: 'Compaction interrupted.',
	reasoning: 'Raciocínio interrompido.'
} as const;

type Status = { action?: string; done?: boolean; error?: boolean; deep_search?: boolean; placement?: string; interrupted?: boolean };
const media = ['stable_diffusion', 'video_generation', 'music_generation', 'model3d_generation'];

// Only backend activity counts. Composer chips and optimistic progress placeholders do not.
export function activeIntegrationStatus(statuses: Status[] = []) {
	for (let i = statuses.length - 1; i >= 0; i--) {
		const status = statuses[i];
		const action = status?.action === 'web_search_queries_generated' ? 'web_search' : status?.action;
		// Learning, like ordinary reasoning, ends with its rendered reasoning block.
		if (!action || !Object.hasOwn(labels, action) || action === 'reasoning' || action === 'guided_learning') continue;
		if (status.error || (status.done !== false && !(action === 'context_compaction' && status.interrupted))) return null;
		const key = action === 'web_search' && status.deep_search ? 'deep_search' : action;
		return { action, done: true, description: labels[key as keyof typeof labels],
			...(action === 'artifact_edit' && status.placement ? { placement: status.placement } : {}) };
	}
	return null;
}

export function interruptedBlockLabel(
	attributes: { type?: string; done?: string; name?: string } | null,
	cancelled: boolean, lesson = false, deepSearch = false
) {
	if (!cancelled || attributes?.done !== 'false') return null;
	if (attributes.type === 'reasoning') return lesson ? labels.guided_learning : labels.reasoning;
	if (attributes.type !== 'tool_calls') return null;
	switch (attributes.name) {
		case 'create_downloadable_file':
		case 'inspect_document_file': return labels.file_generation;
		case 'fetch_url':
		case 'search_web': return deepSearch ? labels.deep_search : labels.web_search;
		default: return null;
	}
}

export function interruptedIntegrationStatus(message: any, parent?: any) {
	if (!message?.generationInterrupted || !message.done || message.error) return null;
	// A correction is one task with many individually completed steps.
	if (message.artifact_edit === true || (parent?.artifact_edit && parent.id && parent.artifact_edit_owner === parent.id)) {
		return message.files?.length ? null : { action: 'artifact_edit', done: true, description: labels.artifact_edit };
	}
	const active = activeIntegrationStatus(message.statusHistory);
	if (active) return active;
	// A submitted media turn owns its queue slot even before the first progress event.
	if (message.content || message.files?.length || message.statusHistory?.some((s: Status) => media.includes(s.action ?? ''))) return null;
	const action = media.find(key => parent?.composerIntegration?.native === key ||
		parent?.standalone_media_features?.[key] === true || message.video_generation_features?.[key] === true ||
		parent?.video_generation_features?.[key] === true || message.model === 'neve-media/' + key);
	return action ? { action, done: true, description: labels.stable_diffusion } : null;
}

export function interruptedPlaceholderLabel(message: any, status: {action?: string} | null) {
	if (status?.action === 'context_compaction') return labels.context_compaction;
	if (status || !message?.generationInterrupted || !message.done || message.error || String(message.content ?? '').trim() ||
		message.files?.length || message.code_executions?.length) return null;
	return 'Response interrupted.';
}
