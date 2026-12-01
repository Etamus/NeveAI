import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { getMediaAttachmentPolicy, filterMediaAttachments } from './mediaAttachmentPolicy';
import { labelModel3dViews, model3dSides, savedModel3dFeatures, validModel3dViews } from './model3dViews';

const images = ['front', 'back', 'right', 'left'].map(id => ({ type: 'file', content_type: 'image/png', id, url: id }));
describe('Pixal3D real views', () => {
	it('maps the visible sides to actual mesh input ports, including a front/back pair', () => {
		const backend = readFileSync('backend/neveai/routers/model3d_generation.py', 'utf8');
		const ports = [...(backend.match(/^VIEW_ORDER = \(([^)]+)\)/m)?.[1] ?? '').matchAll(/["'](\w+)["']/g)].map(match => match[1]);
		expect(model3dSides.slice(0, 2)).toEqual(['front', 'back']);
		expect(model3dSides).toEqual(ports);
	});
	it('keeps one through four original images in order, uploaded or inline', () => {
		for (let n = 1; n <= 4; n++) expect(validModel3dViews(images.slice(0, n))).toBe(true);
		expect(validModel3dViews([{ type: 'image', url: 'data:image/png;base64,abc' }])).toBe(true);
		const policy = getMediaAttachmentPolicy(false, '', false, false, 'normal', true);
		expect(filterMediaAttachments(policy, [images[0], {type: 'text'}, ...images.slice(1), images[0]])).toEqual(images);
	});
	it('blocks invalid sends and incomplete uploads', () => {
		for (const files of [[], [...images, images[0]], [{type: 'text'}], [{type: 'image'}],
			[images[0], images[0]], [{...images[0], model3d_view:'rear'}],
			images.slice(0, 2).map(file => ({...file, model3d_view:'front'})),
			[{...images[0], status: 'error'}], [{...images[0], status: 'uploading'}]]) expect(validModel3dViews(files)).toBe(false);
	});
	it('retains the camera after removing, replacing or reordering other attachments', () => {
		const labeled = labelModel3dViews(images);
		expect(labeled.map(f => f.model3d_view)).toEqual(model3dSides);
		const pair = [labeled[2], labeled[0]];
		expect(labelModel3dViews(pair).map(f => f.model3d_view)).toEqual(['right', 'front']);
		expect(validModel3dViews(pair)).toBe(true);
		expect(labelModel3dViews([pair[0], images[1]]).map(f => f.model3d_view)).toEqual(['right', 'front']);
	});
	it('uses original quality for edited mesh turns, including old turns with a chat model selected', () => {
		const saved = {model3d_generation: true, model3d_quality: 'high'};
		const reply = {statusHistory: [{action: 'model3d_generation', quality: 'draft'}]};
		expect(savedModel3dFeatures({standalone_media_features: saved}, [reply])).toBe(saved);
		expect(savedModel3dFeatures({}, [reply])).toEqual({...saved, model3d_quality: 'draft'});
		expect(savedModel3dFeatures({}, [])).toBeNull();
	});
});
