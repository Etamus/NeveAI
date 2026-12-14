import { afterEach, expect, it, vi } from 'vitest';
import { get } from 'svelte/store';
import { createCopyFeedback } from './copyFeedback';

afterEach(() => vi.useRealTimers());

it('shows success only after the write and restarts the feedback timer', async () => {
	vi.useFakeTimers();
	const feedback = createCopyFeedback();
	let finish!: (result: boolean) => void;
	const pending = feedback.run(() => new Promise(resolve => { finish = resolve; }));
	expect(get(feedback.copied)).toBe(false);
	finish(true);
	await pending;
	expect(get(feedback.copied)).toBe(true);
	vi.advanceTimersByTime(1000);
	await feedback.run(() => true);
	vi.advanceTimersByTime(500);
	expect(get(feedback.copied)).toBe(true);
	vi.advanceTimersByTime(1000);
	expect(get(feedback.copied)).toBe(false);
});

it('does not show a check for failed writes, rejections or a stale write after reset', async () => {
	const feedback = createCopyFeedback();
	await feedback.run(() => false);
	expect(get(feedback.copied)).toBe(false);
	await feedback.run(() => Promise.reject(new Error('Denied')));
	expect(get(feedback.copied)).toBe(false);
	let finish!: (result: boolean) => void;
	const pending = feedback.run(() => new Promise(resolve => { finish = resolve; }));
	feedback.reset();
	finish(true);
	await pending;
	expect(get(feedback.copied)).toBe(false);
});
