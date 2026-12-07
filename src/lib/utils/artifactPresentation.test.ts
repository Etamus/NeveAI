import { readFileSync } from 'node:fs';
import { expect, it } from 'vitest';

it('uses exactly the current sidebar download SVG in artifact cards', () => {
	const sidebar = readFileSync(new URL('../components/chat/Artifacts.svelte', import.meta.url), 'utf8');
	const cards = readFileSync(new URL('../components/chat/Messages/ArtifactCards.svelte', import.meta.url), 'utf8');
	const resultCard = readFileSync(new URL('../components/common/GeneratedResultCard.svelte', import.meta.url), 'utf8');
	const downloadSvg = /<svg\b[^>]*><path\b[^>]*d="M4 17v2[^\"]*"[^>]*\/><\/svg>/;
	const sidebarSvg = sidebar.match(downloadSvg)?.[0];
	expect(sidebarSvg).toBeDefined();
	expect(cards).toContain('<GeneratedResultCard ');
	const cardSvg = resultCard.match(downloadSvg)?.[0];
	for (const svg of [sidebarSvg, cardSvg]) {
		for (const attr of ['viewBox="0 0 24 24"', 'stroke-width="2"', 'stroke="currentColor"', 'fill="none"', 'class="size-[18px]"']) {
			expect(svg).toContain(attr);
		}
	}
	expect(cardSvg?.split('<path')[1]).toBe(sidebarSvg?.split('<path')[1]);
});
