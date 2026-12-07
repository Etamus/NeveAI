import { describe, expect, it, vi } from 'vitest';
import { uniqueChatAttachments } from './chatAttachments';

describe('chat attachment deduplication', () => {
	it('keeps order and distinct retrieval variants even when the file ID matches', () => {
		const first = { id: 'a', name: 'Same', full_context: false };
		const variant = { ...first, full_context: true };
		const other = { ...first, id: 'b' };
		const legacy = { name: 'Same', content: 'inline' };
		const items = [first, other, { ...first }, legacy, variant, first, { ...legacy }, { ...variant }];
		const result = uniqueChatAttachments(items);
		expect(result).toEqual([first, other, legacy, variant]);
		expect(result[0]).toBe(first);
		expect(result[2]).toBe(legacy);
	});

	it('matches the original JSON comparison for mixed current and legacy records', () => {
		const items = Array.from({ length: 64 }, (_, i) => ({
			...(i % 4 ? { id: String(i % 3) } : {}), value: [i % 4, { a: i % 6 }],
			name: 'test', ...(i % 2 ? { content_type: undefined } : {})
		}));
		const original = items.filter((item, index, all) =>
			all.findIndex(other => JSON.stringify(other) === JSON.stringify(item)) === index);
		expect(uniqueChatAttachments(items)).toEqual(original);
	});

	it('does not serialize inline contents of unrelated files', () => {
		const items = Array.from({ length: 32 }, (_, i) => ({ id: String(i), content: 'x'.repeat(65536) }));
		const stringify = vi.spyOn(JSON, 'stringify');
		try {
			const result = uniqueChatAttachments([...items, ...items]);
			const calls = stringify.mock.calls.length;
			expect(calls).toBe(0);
			expect(result).toEqual(items);
		} finally { stringify.mockRestore(); }
	});
});
