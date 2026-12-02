import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

export type ViewMode = 'textured' | 'solid' | 'wire' | 'normals' | 'skeleton';
export type Asset = {model: THREE.Group; bytes: number; release: () => void};
export async function decodeMesh(buffer: ArrayBuffer): Promise<Asset> {
	const {scene: model} = await new GLTFLoader().parseAsync(buffer, '');
	function release() {
		const textures = new Set<InstanceType<typeof THREE.Texture>>();
		model.traverse(object => {
			if (!(object instanceof THREE.Mesh)) return;
			object.geometry.dispose();
			for (const material of [object.material].flat()) {
				for (const value of Object.values(material)) if (value instanceof THREE.Texture) textures.add(value);
				material.dispose();
			}
		});
		for (const texture of textures) {
			texture.dispose();
			if (typeof ImageBitmap !== 'undefined' && texture.image instanceof ImageBitmap) texture.image.close();
		}
	}
	let size = 0;
	const textures = new Set<InstanceType<typeof THREE.Texture>>();
	model.traverse(obj => {
		if (!(obj instanceof THREE.Mesh)) return;
		for (const attr of Object.values(obj.geometry.attributes) as {array: {byteLength: number}}[]) size += attr.array.byteLength;
		size += obj.geometry.index?.array.byteLength ?? 0;
		for (const material of [obj.material].flat()) for (const value of Object.values(material))
			if (value instanceof THREE.Texture) textures.add(value);
	});
	for (const tex of textures) {
		const image = tex.image as {width?: number; height?: number} | null;
		size += (image?.width || 0) * (image?.height || 0) * 4;
	}
	return {model, bytes:size, release};
}

export function renderMesh(canvas: HTMLCanvasElement | OffscreenCanvas, asset: Asset, pixelRatio: number) {
	const {model} = asset;
	const renderer = new THREE.WebGLRenderer({canvas, antialias: true, alpha: true});
	renderer.setPixelRatio(pixelRatio);
	const scene = new THREE.Scene();
	scene.add(model, new THREE.HemisphereLight(0xffffff, 0x80859a, 2));
	const key = new THREE.DirectionalLight(0xffffff, 3);
	key.position.set(3, 5, 4);
	scene.add(key);
	const bounds = new THREE.Box3().setFromObject(model);
	const center = bounds.getCenter(new THREE.Vector3());
	const radius = bounds.getBoundingSphere(new THREE.Sphere()).radius || 1;
	const camera = new THREE.PerspectiveCamera(38, 1, radius / 100, radius * 100);
	camera.position.copy(center).addScaledVector(new THREE.Vector3(.55, .33, 1).normalize(), radius * 3.6);
	let hasSkeleton = false;
	const render = () => renderer.render(scene, camera);
	const meshes: InstanceType<typeof THREE.Mesh>[] = [];
	model.traverse(obj => {
		if (obj instanceof THREE.Mesh) meshes.push(obj);
		if (obj instanceof THREE.Bone && obj.parent instanceof THREE.Bone) hasSkeleton = true;
	});
	const originals = meshes.map(mesh => mesh.material);
	const solid = new THREE.MeshStandardMaterial({ color: 0xc3c8ce, roughness: 0.9, side: THREE.DoubleSide });
	const wire = new THREE.MeshBasicMaterial({ color: 0x618fc7, wireframe: true });
	const normals = new THREE.MeshNormalMaterial({ side: THREE.DoubleSide });
	// Pixal3D can export only positions and UVs. Use face derivatives
	// for inspection instead of shading those surfaces with zero normals.
	const flatSolid = solid.clone();
	const flatNormals = normals.clone();
	flatSolid.flatShading = flatNormals.flatShading = true;
	let bones: InstanceType<typeof THREE.SkeletonHelper> | undefined;
	const applyView = (selected: ViewMode) => {
		if (selected === 'skeleton' && hasSkeleton && !bones) {
			bones = new THREE.SkeletonHelper(model);
			bones.renderOrder = 1;
			scene.add(bones);
		}
		if (bones) bones.visible = selected === 'skeleton';
		meshes.forEach((mesh, i) => {
			const smooth = !!mesh.geometry.getAttribute('normal');
			mesh.material = selected === 'wire' ? wire : selected === 'normals' ? (smooth ? normals : flatNormals) :
				selected === 'solid' || selected === 'skeleton' ? (smooth ? solid : flatSolid) : originals[i];
		});
	};
	return {
		center: center.toArray(), radius, hasSkeleton,
		view: applyView,
		frame(width: number, height: number, position: number[], quaternion: number[]) {
			camera.aspect = width / height;
			camera.position.fromArray(position);
			camera.quaternion.fromArray(quaternion);
			camera.updateProjectionMatrix();
			if (canvas.width !== Math.floor(width * pixelRatio) || canvas.height !== Math.floor(height * pixelRatio))
				renderer.setSize(width, height, false);
			render();
		},
		dispose() {
			meshes.forEach((mesh, i) => { mesh.material = originals[i]; });
			bones?.dispose();
			solid.dispose(); wire.dispose(); normals.dispose(); flatSolid.dispose(); flatNormals.dispose();
			model.removeFromParent();
			renderer.dispose();
			renderer.forceContextLoss();
		}
	};
}
