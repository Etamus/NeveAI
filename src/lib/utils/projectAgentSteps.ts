export type CodingCheckScreenshot = { file_id?: string; inline?: string };
export type ProjectStep = { action: string; step: number; description: string; done: boolean; screenshot?: CodingCheckScreenshot };

// project_agent is the historical name; it is recognized only for display.
export const isFileEditStep = (action?: string) => action === 'artifact_edit' || action === 'project_agent';

export function isCodingFallback(status?: { action?: string; description?: string; coding_phase?: string }) {
	return status?.action === 'artifact_edit' && (status.coding_phase === 'fallback' ||
		status.description === 'The edit did not complete. The model will generate a new version for review.' ||
		status.description === 'A edi\u00e7\u00e3o n\u00e3o foi conclu\u00edda. O modelo vai gerar uma nova vers\u00e3o para revis\u00e3o.');
}

export function isPostCodingReview(status: { action?: string; description?: string; placement?: string }) {
	return status.action === 'artifact_edit' && (status.placement === 'after_content'
		// Older chat snapshots did not record a placement field.
		|| status.description === 'Reviewing the generated code.' || status.description === 'Revisando o código gerado.');
}

export function splitCodingReviewStatuses<T extends { action?: string; description?: string; placement?: string }>(statuses: T[]) {
	const legacyReview = !statuses.some(status => status.action === 'artifact_edit' && status.placement) && statuses.some(isPostCodingReview);
	const after = (status: T) => isFileEditStep(status.action) && (legacyReview || status.placement === 'after_content');
	return { before: statuses.filter(status => !after(status)), after: statuses.filter(after) };
}

const oldEditLabels = new Map([
	['Busca.', 'Searching the file for relevant passages.'],
	['Search.', 'Searching the file for relevant passages.'],
	['Review did not complete. The original answer was preserved.', 'The original code was preserved.'],
	['The original answer was preserved.', 'The original code was preserved.'],
	['Revisão não concluída. A resposta original foi preservada.', 'The original code was preserved.'],
	['A resposta original foi preservada.', 'The original code was preserved.'],
	['Leitura do trecho.', 'Reading the selected passage in context.'],
	['Read excerpt.', 'Reading the selected passage in context.'],
	['Edição exata.', 'Applying a targeted change to the file.'],
	['Exact edit.', 'Applying a targeted change to the file.'],
	['Envio.', 'Submitting the changes for validation.'],
	['Submit.', 'Submitting the changes for validation.']
]);

// Old snapshots may include presentation markers as part of the saved label.
const plainLabel = (label: string) => label.trim().replace(
	/^(?:(?:\(\d+\)|\d+[.)]|[-*+])(?:\s+|$)|[\u2022\u2023\u2043\u2219\u25aa\u25ab\u25cf\u25cb\u25e6\u2713\u2714]\s*)+/u, ''
);

export function visibleProjectSteps(history: Partial<ProjectStep & { hidden: boolean }>[], translate: (s: string) => string) {
	const events = history.filter(s => isFileEditStep(s?.action) && !s.hidden)
		.sort((a, b) => (a.step ?? Infinity) - (b.step ?? Infinity));
	const rows = new Map<string, { description: string; active: boolean; screenshot?: CodingCheckScreenshot }>();
	for (const [i, item] of events.entries()) {
		const raw = plainLabel(item.description ?? '');
		const label = item.action === 'artifact_edit' ? raw.replace(/\s*\((?:tentativa|attempt) [1-3]\/3\)\.?$/i, '.') : raw;
		if (!label) continue;
		const description = plainLabel(translate(item.action === 'artifact_edit' ? oldEditLabels.get(label) ?? label : label)).replace(/\s+/g, ' ');
		if (!description) continue;
		const screenshot = item.screenshot ?? rows.get(description)?.screenshot;
		rows.set(description, { description, active: !item.done && i === events.length - 1, ...(screenshot && { screenshot }) });
	}
	return [...rows.values()];
}

// A snapshot may already include some events received while the conversation was reopening.
export function mergeProjectSteps<T extends { action?: string; step?: number }>(history: T[], incoming: T[]): T[] {
	const merged = history.slice();
	for (const item of incoming) {
		const index = Number.isInteger(item.step) ? merged.findIndex(s => s.action === item.action && s.step === item.step) : -1;
		if (index < 0) merged.push(item);
		else merged[index] = item;
	}
	return merged;
}
