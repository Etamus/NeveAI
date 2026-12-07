// Keep function names from generated scripts, never blob URLs, wrapped line numbers or raw stack text.
export function artifactStackSymbols(stack: unknown): string[] {
	if (typeof stack !== 'string') return [];
	const names = new Set<string>();
	for (const line of stack.slice(0, 8192).split('\n').slice(0, 24)) {
		const name = (line.match(/^\s*at (?:async )?(?:new )?([\w$.]+) \(blob:/) ??
			line.match(/^([\w$.]+)@blob:/))?.[1]?.split('.').pop();
		if (name && /^[A-Za-z_$][\w$]{0,79}$/.test(name)) names.add(name);
		if (names.size === 4) break;
	}
	return [...names];
}

export function boundedStackSymbols(value: unknown): string[] {
	return Array.isArray(value) ? value.slice(0, 4).filter((s): s is string =>
		typeof s === 'string' && /^[A-Za-z_$][\w$]{0,79}$/.test(s)) : [];
}
