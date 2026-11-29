export const model3dProfiles = [
	{ id: 'standard', label: 'Default' }, { id: 'draft', label: 'Low' }, { id: 'high', label: 'High' }
] as const;
export type Model3dQuality = (typeof model3dProfiles)[number]['id'];
export const normalizeModel3dQuality = (value: unknown): Model3dQuality =>
	value === 'draft' || value === 'high' ? value : 'standard';
