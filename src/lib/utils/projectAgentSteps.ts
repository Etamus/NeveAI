export type ProjectStep = { action: string; step: number; description: string; done: boolean };

// project_agent is the historical name; it is recognized only for display.
export const isFileEditStep = (action?: string) => action === 'artifact_edit' || action === 'project_agent';

const oldEditLabels = new Map([
	['Busca.', 'Searching the file for relevant passages.'],
	['Search.', 'Searching the file for relevant passages.'],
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
	const rows = new Map<string, { description: string; active: boolean }>();
	for (const [i, item] of events.entries()) {
		const raw = plainLabel(item.description ?? '');
		const label = item.action === 'artifact_edit' ? raw.replace(/\s*\((?:tentativa|attempt) [1-3]\/3\)\.?$/i, '.') : raw;
		if (!label) continue;
		const description = plainLabel(translate(item.action === 'artifact_edit' ? oldEditLabels.get(label) ?? label : label)).replace(/\s+/g, ' ');
		if (!description) continue;
		rows.set(description, { description, active: !item.done && i === events.length - 1 });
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
