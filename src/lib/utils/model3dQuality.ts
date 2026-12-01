export const model3dProfiles = [
	{ id: 'standard', label: 'Default' }, { id: 'draft', label: 'Low' }, { id: 'high', label: 'High' }
] as const;
export type Model3dQuality = (typeof model3dProfiles)[number]['id'];
export const normalizeModel3dQuality = (value: unknown): Model3dQuality =>
	value === 'draft' || value === 'high' ? value : 'standard';

const preferenceKey = 'neveai.model3dQuality';
export function getModel3dQualityPreference(draft?: unknown): Model3dQuality {
	return normalizeModel3dQuality(
		(typeof localStorage !== 'undefined' && localStorage.getItem(preferenceKey)) || draft
	);
}

export function setModel3dQualityPreference(value: string): Model3dQuality {
	const quality = normalizeModel3dQuality(value);
	localStorage.setItem(preferenceKey, quality);
	return quality;
}
