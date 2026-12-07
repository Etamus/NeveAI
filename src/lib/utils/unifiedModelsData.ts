import type { LocalModel, LocalVramInfo } from '$lib/apis/llamacpp';
import { localModelFileLabel, withLocalModelDisplayName } from '$lib/utils/localModelNames';

export interface UnifiedModelsPreload {
	loaded: boolean;
	runtimeUpdatedAt?: number;
	catalogUpdatedAt?: number;
	localModels: LocalModel[];
	mmProjFiles: string[];
	adminModels: any[];
	workspaceModels: any[];
	baseModels: any[];
	vramInfo: LocalVramInfo | null;
}

export const buildUnifiedAdminModels = (
	localModels: LocalModel[] = [],
	baseModels: any[] = [],
	workspaceModels: any[] = []
) => {
	const localById = new Map(localModels.map((model) => [model.id, model]));
	const currentBaseModels = baseModels.filter((model: any) => {
		const isLocalLlamaCppModel = model?.owned_by === 'llamacpp' || Boolean(model?.llamacpp);
		return !isLocalLlamaCppModel || localById.has(model.id);
	});
	const baseIds = new Set(currentBaseModels.map((model: any) => model.id));
	const validIds = new Set([
		...baseIds,
		...workspaceModels
			.filter((model: any) => baseIds.has(model.id) || localById.has(model.id))
			.map((model: any) => model.id)
	]);

	let adminModels = [...validIds].map((id: string) => {
		const base = currentBaseModels.find((model: any) => model.id === id);
		const workspace = workspaceModels.find((model: any) => model.id === id);
		const model = workspace ? { ...base, ...workspace } : { ...base, is_active: true };
		return withLocalModelDisplayName(model, localById.get(id));
	});

	const registeredIds = new Set(adminModels.map((model: any) => model.id));
	adminModels = [
		...adminModels,
		...localModels
			.filter((model) => model.id && !registeredIds.has(model.id))
			.map((model) => ({
				id: model.id,
				name: localModelFileLabel(model.filename, model.display_name),
				meta: {},
				params: {},
				is_active: true
			}))
	];

	return adminModels;
};
