import type { CatalogOrder, CatalogStats, HFModel, NeveCatalogModel } from '$lib/apis/llamacpp';

const byName = new Intl.Collator(undefined, { numeric:true, sensitivity:'base' });
const title = (repo:string) => repo.split('/').at(-1)!;

export function sortNeveCatalog(rows:NeveCatalogModel[], order?:CatalogOrder, stats:CatalogStats = {}) {
	if (!order) return rows;
	const value = (model: NeveCatalogModel) => {
		const info = stats[model.repo];
		if (order === 'recent') return Date.parse(info?.created ?? '') || 0;
		if (order === 'downloads') return info?.downloads ?? -1;
		return 0;
	};
	return [...rows].sort((a,b) => value(b) - value(a) ||
		byName.compare(title(a.repo || a.name), title(b.repo || b.name)));
}

export function sortHFPage(rows:HFModel[], order:CatalogOrder) {
	// The Hub sorts IDs by owner, but the card title omits the owner.
	if (order === 'name') return [...rows].sort((a,b) => byName.compare(title(a.id), title(b.id)));
	return rows;
}
