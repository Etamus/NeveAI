import { describe, expect, it } from 'vitest';
import { layoutArtifactTabs, moveArtifactTab, type ArtifactTab } from './tabs';

const tabs: ArtifactTab[] = ['one', 'two', 'three', 'four'].map(id => ({
	key: 'preview:' + id, artifactId: id, kind: 'preview', code: null
}));

describe('artifact tab layout', () => {
	it('keeps the active tab visible while keeping the order of hidden tabs', () => {
		const layout = layoutArtifactTabs(tabs, tabs[3].key, 386, true);
		expect(layout.visible).toEqual([tabs[0], tabs[3]]);
		expect(layout.hidden).toEqual([tabs[1], tabs[2]]);
	});
	it('reserves room for the plus and overflow buttons on narrow layouts', () => {
		const layout = layoutArtifactTabs(tabs, tabs[3].key, 180, true);
		expect(layout.visible).toEqual([tabs[3]]);
		expect(layout.tabWidth).toBe(102);
		expect(layout.hidden).toHaveLength(3);
	});
	it('shows every tab when there is enough space', () => {
		expect(layoutArtifactTabs(tabs, tabs[0].key, 662, true).hidden).toEqual([]);
		expect(layoutArtifactTabs([], null, 320, false).visible).toEqual([]);
	});
	it('uses space reclaimed from the plus and keeps exactly the required gap', () => {
		expect(layoutArtifactTabs(tabs.slice(0, 2), tabs[0].key, 308, false).tabWidth).toBe(152);
		expect(layoutArtifactTabs(tabs, tabs[3].key, 180, false).tabWidth).toBe(138);
	});
	it('gives a standalone plus the same spacing as the overflow button', () => {
		expect(layoutArtifactTabs(tabs.slice(0, 1), tabs[0].key, 180, true).tabWidth).toBe(138);
		expect(layoutArtifactTabs(tabs.slice(0, 2), tabs[0].key, 350, true).hidden).toHaveLength(0);
		expect(layoutArtifactTabs(tabs.slice(0, 2), tabs[0].key, 349, true).hidden).toHaveLength(1);
	});
	it('reorders tabs without losing hidden tabs or changing the selected tab object', () => {
		const [one, two, three, four] = tabs;
		expect(moveArtifactTab(tabs, one.key, three.key, true)).toEqual([two, three, one, four]);
		expect(moveArtifactTab(tabs, four.key, one.key, false)).toEqual([four, one, two, three]);
		expect(moveArtifactTab(tabs, two.key, one.key, true)).toBe(tabs);
		expect(moveArtifactTab(tabs, two.key, 'unknown', true)).toBe(tabs);
	});
});
