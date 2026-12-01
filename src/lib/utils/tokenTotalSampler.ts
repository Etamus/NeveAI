export type TokenTotals = { own: number; liveShared: number };

// Sample both parts of the same meter together, without throttling generation.
export function createTokenTotalSampler(publish: (totals: TokenTotals) => void, interval = 2000) {
	let key: unknown;
	let initialized = false;
	let displayed: TokenTotals | undefined;
	let pending: TokenTotals;
	const changed = () => displayed?.own !== pending.own ||
		displayed.liveShared !== pending.liveShared;
	let nextAt = 0;
	let timer: ReturnType<typeof setTimeout> | undefined;
	const clear = () => { clearTimeout(timer); timer = undefined; };
	const emit = () => {
		clear();
		nextAt = Date.now() + interval;
		if (changed()) publish(pending);
		displayed = pending;
		initialized = true;
	};
	return {
		update(nextKey: unknown, totals: TokenTotals, active: boolean, capacity?: number | null) {
			// A malformed local reading must not replace the last valid count for this reply.
			pending = capacity && totals.own > capacity && nextKey === key && pending?.own <= capacity
				? {...totals, own: pending.own} : totals;
			const firstOwn = !displayed?.own && totals.own > 0;
			const firstShared = !displayed?.liveShared && totals.liveShared;
			const released = displayed && totals.liveShared < displayed.liveShared;
			if (!initialized || nextKey !== key || !active || firstOwn || firstShared || released) {
				key = nextKey;
				emit();
			} else if (changed() && !timer) {
				const remaining = nextAt - Date.now();
				if (remaining <= 0) emit();
				else timer = setTimeout(emit, remaining);
			}
		},
		destroy: clear,
	};
}
