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
