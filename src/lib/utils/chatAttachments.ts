// An ID only narrows the comparison: the same file can have different retrieval settings.
export function uniqueChatAttachments<T extends object>(attachments: T[]): T[] {
	if (attachments.length < 2) return attachments;
	const byId = new Map<string | undefined, { first: T; signatures?: Set<string> }>();
	return attachments.filter(item => {
		const id = (item as { id?: unknown }).id;
		const key = typeof id === 'string' ? id : undefined;
		const bucket = byId.get(key);
		if (!bucket) {
			byId.set(key, { first: item });
			return true;
		}
		if (bucket.first === item) return false;
		const signatures = bucket.signatures ??= new Set([JSON.stringify(bucket.first)]);
		const signature = JSON.stringify(item);
		if (signatures.has(signature)) return false;
		signatures.add(signature);
		return true;
	});
}
