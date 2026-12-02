import { decodeMesh, renderMesh, type Asset, type ViewMode } from './meshRenderer';

let asset: Asset | undefined;
let scene: ReturnType<typeof renderMesh> | undefined;
self.onmessage = async ({data}) => {
	try {
		switch (data.type) {
			case 'open':
				if (!asset) asset = await decodeMesh(data.buffer);
				scene = renderMesh(data.canvas, asset, data.dpr);
				self.postMessage({type:'ready', center:scene.center, radius:scene.radius, hasSkeleton:scene.hasSkeleton, bytes:asset.bytes});
				break;
			case 'view': scene?.view(data.mode as ViewMode); break;
			case 'frame':
				scene?.frame(data.width, data.height, data.position, data.quaternion);
				self.postMessage({type:'painted'});
				break;
			case 'sleep':
				scene?.dispose();
				scene = undefined;
				break;
		}
	} catch { self.postMessage({type:'failed'}); }
};
