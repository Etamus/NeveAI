import { normalizeModel3dQuality } from './model3dQuality';

export const model3dSides = ['front', 'back', 'right', 'left'] as const;
export type Model3dSide = typeof model3dSides[number];
export const model3dViewLabels: Record<Model3dSide, string> = {
	front: 'Front view', back: 'Back view', right: 'Right view', left: 'Left view'
};
export const model3dViewError = 'Attach one to four images of the same object to create a 3D model.';

export function labelModel3dViews(files: any[]) {
	const free = model3dSides.filter(side => !files.some(file => file?.model3d_view === side));
	return files.map(file => file?.model3d_view ? file : {...file, model3d_view: free.shift()});
}

export function validModel3dViews(files: any[] = []) {
	const sides = files.map(file => file?.model3d_view).filter(side => side !== undefined);
	const identities = files.map(file => file?.id || file?.url);
	return files.length > 0 && files.length <= model3dSides.length && sides.every(side => model3dSides.includes(side)) &&
		new Set(identities).size === files.length && new Set(sides).size === sides.length && files.every(file =>
		(file?.type === 'image' || file?.content_type?.startsWith('image/')) &&
		(file.url || file.id) && file.status !== 'uploading' && file.status !== 'error');
}

export function savedModel3dFeatures(message: any, children: any[] = []) {
	if (message?.standalone_media_features?.model3d_generation) return message.standalone_media_features;
	// Older turns with a chat model selected only saved the mesh settings on the reply.
	const status = children.flatMap(child => child?.statusHistory ?? [])
		.find(item => item.action === 'model3d_generation');
	return status ? { model3d_generation: true, model3d_quality: normalizeModel3dQuality(status.quality) } : null;
}
