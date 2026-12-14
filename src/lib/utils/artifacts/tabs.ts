export type ArtifactTab = { key: string; artifactId: string; kind: 'preview' | 'code'; code: string | null };
export const artifactTabGap = 4;
export const artifactTabActionGap = 10;
export const artifactTabControlWidth = 32;

export function layoutArtifactTabs(tabs: ArtifactTab[], active: string | null, width: number, canAdd: boolean) {
	const preferred = 152;
	const gap = artifactTabGap;
	const firstControl = artifactTabControlWidth + artifactTabActionGap;
	const addOnly = canAdd && tabs.length ? firstControl : 0;
	const overflow = tabs.length > 1 && tabs.length * (preferred + gap) - gap + addOnly > width;
	const reserved = overflow ? firstControl + (canAdd ? artifactTabControlWidth + gap : 0) : addOnly;
	const available = Math.max(0, width - reserved);
	const count = Math.max(1, Math.floor((available + gap) / (preferred + gap)));
	const visible = tabs.slice(0, count);
	const selected = tabs.find((tab) => tab.key === active);
	if (selected && !visible.includes(selected)) visible[visible.length - 1] = selected;
	return {
		visible,
		hidden: tabs.filter((tab) => !visible.includes(tab)),
		tabWidth: Math.min(preferred, Math.max(0, (available - gap * (visible.length - 1)) / (visible.length || 1)))
	};
}

export function moveArtifactTab(tabs: ArtifactTab[], key: string, target: string, after: boolean) {
	const from = tabs.findIndex(tab => tab.key === key);
	if (from === -1 || key === target) return tabs;
	const result = tabs.filter(tab => tab.key !== key);
	const to = result.findIndex(tab => tab.key === target);
	if (to === -1 || from === to + Number(after)) return tabs;
	result.splice(to + Number(after), 0, tabs[from]);
	return result;
}
