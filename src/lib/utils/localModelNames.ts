// Older servers do not supply display_name. Decode only the namespace produced by local_filename.
export function localModelFileLabel(filename: string, displayName?: string) {
	if (displayName) return displayName;
	const stem = filename.replace(/\.gguf$/i, '');
	const short = /^[0-9a-f]{16}--(.+)$/.exec(stem);
	if (short) return short[1];
	const [owner, repo, ...tail] = stem.split('--');
	const file = tail.join('--');
	const validPart = (part: string) => /^[a-z0-9][a-z0-9_.-]{0,95}$/i.test(part) && !part.includes('..');
	if (!file || !validPart(owner) || !validPart(repo)) return stem;
	return file.replace(/^[0-9a-f]{8}--(?=.)/, '');
}

type CatalogEntry = {
	id: string;
	name: string;
	preset?: boolean;
	base_model_id?: string;
	llamacpp?: { filename?: string };
	meta?: { neve_catalog_id?: string };
	info?: { name?: string; base_model_id?: string; meta?: { neve_catalog_id?: string } };
};

export function withLocalModelDisplayName<T extends CatalogEntry>(
	model: T, local?: { filename: string; display_name?: string }
): T {
	if (!model.id?.startsWith('local/') || model.preset || model.base_model_id || model.info?.base_model_id
		|| model.meta?.neve_catalog_id || model.info?.meta?.neve_catalog_id) return model;
	const filename = local?.filename ?? model.llamacpp?.filename ?? model.id.slice(6) + '.gguf';
	const stem = filename.replace(/\.gguf$/i, '');
	const label = localModelFileLabel(filename, local?.display_name);
	if (label === stem || label === model.name) return model;
	// Match the old Python .title() default, including the two spaces at each namespace separator.
	const legacyTitle = stem.replace(/[-_]/g, ' ').toLowerCase()
		.replace(/\p{L}+/gu, word => word[0].toUpperCase() + word.slice(1));
	if (model.name !== stem && model.name !== legacyTitle) return model;
	return { ...model, name: label, ...(model.info?.name === model.name && { info: { ...model.info, name: label } }) };
}
