import { PerspectiveCamera, Vector3 } from 'three';
import { decodeMesh, renderMesh } from '../components/common/meshRenderer';

export const posterSize = 384;

export async function meshPosterFrame(
	source: Blob, canvas: HTMLCanvasElement | OffscreenCanvas, signal?: AbortSignal
): Promise<Blob> {
	const buffer = await source.arrayBuffer();
	signal?.throwIfAborted();
	const asset = await decodeMesh(buffer);
	try {
		signal?.throwIfAborted();
		const scene = renderMesh(canvas, asset, 1);
		try {
			const center = new Vector3().fromArray(scene.center);
			const camera = new PerspectiveCamera();
			camera.position.copy(center).addScaledVector(new Vector3(.55, .33, 1).normalize(), scene.radius * 3.6);
			camera.lookAt(center);
			scene.frame(posterSize, posterSize, camera.position.toArray(), camera.quaternion.toArray());
			// Snapshot in the same task as the draw; WebGL need not preserve its drawing buffer.
			return await ('convertToBlob' in canvas
				? canvas.convertToBlob({type: 'image/webp', quality: .9})
				: new Promise<Blob>((resolve, reject) => canvas.toBlob(
					blob => blob ? resolve(blob) : reject(new Error('Unable to encode mesh poster')),
					'image/webp', .9
				)));
		} finally {
			scene.dispose();
		}
	} finally {
		asset.release();
		canvas.width = canvas.height = 1;
	}
}
