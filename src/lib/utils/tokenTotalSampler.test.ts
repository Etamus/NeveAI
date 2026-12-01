import { afterEach, describe, expect, it, vi } from 'vitest';
import { createTokenTotalSampler } from './tokenTotalSampler';

afterEach(() => { vi.useRealTimers(); });
const totals = (own: number, liveShared = 0) => ({ own, liveShared });
describe('sampled token totals', () => {
	it('publishes first consumption and sharing immediately, then samples both every two seconds', () => {
		vi.useFakeTimers();
		const publish = vi.fn(), sampler = createTokenTotalSampler(publish);
		sampler.update('a', totals(0), true);
		sampler.update('a', totals(100), true);
		expect(publish.mock.calls).toEqual([[totals(0)], [totals(100)]]);
		vi.advanceTimersByTime(500);
		sampler.update('a', totals(105), true);
		sampler.update('a', totals(100, 80), true);
		const leading = [[totals(0)], [totals(100)], [totals(100, 80)]];
		expect(publish.mock.calls).toEqual(leading);
		vi.advanceTimersByTime(1999);
		sampler.update('a', totals(115, 200), true);
		expect(publish.mock.calls).toEqual(leading);
		vi.advanceTimersByTime(1);
		expect(publish.mock.calls).toEqual([...leading, [totals(115, 200)]]);
		sampler.update('a', totals(115, 240), true);
		vi.advanceTimersByTime(2000);
		expect(publish.mock.calls.at(-1)).toEqual([totals(115, 240)]);
		sampler.update('a', totals(115, 80), true);
		expect(publish.mock.calls.at(-1)).toEqual([totals(115, 80)]);
		sampler.update('a', totals(115), true);
		expect(publish.mock.calls.at(-1)).toEqual([totals(115)]);
		sampler.destroy();
	});
	it('shows shared usage first if a peer is already running, then shows the first local tokens immediately', () => {
		vi.useFakeTimers();
		const publish = vi.fn(), sampler = createTokenTotalSampler(publish);
		sampler.update('a', totals(0), true);
		sampler.update('a', totals(0, 400), true);
		sampler.update('a', totals(22, 400), true);
		expect(publish.mock.calls).toEqual([[totals(0)], [totals(0, 400)], [totals(22, 400)]]);
		expect(vi.getTimerCount()).toBe(0);
	});
	it('finalization publishes immediately and cancels pending updates', () => {
		vi.useFakeTimers();const publish=vi.fn(), sampler=createTokenTotalSampler(publish);
		sampler.update('a', totals(100, 40), true);sampler.update('a', totals(110, 50), true);sampler.update('a', totals(115), false);
		expect(publish.mock.calls).toEqual([[totals(100, 40)],[totals(115)]]);vi.advanceTimersByTime(7000);
		expect(publish).toHaveBeenCalledTimes(2);
	});
	it('drops a released peer before the next tick and never republishes the pending shared count', () => {
		vi.useFakeTimers();
		const publish = vi.fn(), sampler = createTokenTotalSampler(publish);
		sampler.update('a', totals(2000, 4000), true);
		sampler.update('a', totals(2100, 4300), true);
		sampler.update('a', totals(2100, 1000), true);
		expect(publish.mock.calls.at(-1)).toEqual([totals(2100, 1000)]);
		sampler.update('a', totals(2200, 0), true);
		vi.advanceTimersByTime(2000);
		expect(publish.mock.calls).toEqual([[totals(2000, 4000)], [totals(2100, 1000)], [totals(2200)]]);
	});
	it('switching branches or chats never publishes the old pending total', () => {
		vi.useFakeTimers();const publish=vi.fn(), sampler=createTokenTotalSampler(publish);
		sampler.update('a',totals(100, 40),true);sampler.update('a',totals(200, 80),true);sampler.update('b',totals(500),true);
		vi.advanceTimersByTime(7000);expect(publish.mock.calls).toEqual([[totals(100, 40)],[totals(500)]]);
	});
	it('does not poll identical totals and releases its timer on destruction', () => {
		vi.useFakeTimers();const publish=vi.fn(), sampler=createTokenTotalSampler(publish);
		sampler.update('a',totals(100),true);sampler.update('a',totals(100),true);expect(vi.getTimerCount()).toBe(0);
		sampler.update('a',totals(200),true);sampler.destroy();vi.advanceTimersByTime(7000);
		expect(publish.mock.calls).toEqual([[totals(100)]]);
	});
});
