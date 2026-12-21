import { expect, it } from 'vitest';
import { sortHFPage, sortNeveCatalog } from './catalogSort';
import type { NeveCatalogModel } from '$lib/apis/llamacpp';
import { releaseExcerpt } from './updateToast';

it('orders curated models by each field without changing the source', () => {
	const rows = [{ repo:'n/Z', size_label:'2 GB' },{ repo:'n/A', size_label:'800 MB' }] as NeveCatalogModel[];
	const stats = {'n/Z': {downloads:100, created:'2020-01-01'}, 'n/A': {downloads:20, created:'2021-01-01'}};
	expect(sortNeveCatalog(rows,'name')[0].repo).toBe('n/A');
	expect(sortNeveCatalog(rows,'downloads',stats)[0].repo).toBe('n/Z');
	expect(sortNeveCatalog(rows,'recent',stats)[0].repo).toBe('n/A');
	expect(rows[0].repo).toBe('n/Z');
});

it('orders Hugging Face cards by visible name across pages', () => {
	const rows = ['a/Z','b/A','c/B'].map((id,i) => ({id, downloads:0, likes:0, size:i}));
	expect(sortHFPage(rows,'name')[0].id).toBe('b/A');
});

it('extracts descriptive text, not markup or release headings', () => {
	expect(releaseExcerpt('<details open>\n\njinja : fix dictsort (#35099)\n</details>')).toBe('jinja : fix dictsort (#35099)');
	expect(releaseExcerpt('## Novidades\n- **Corrigi** a instalação.\n- Outro')).toBe('Corrigi a instalação.');
});
