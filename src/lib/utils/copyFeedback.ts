import { onDestroy } from 'svelte';
import { writable } from 'svelte/store';

export function createCopyFeedback(duration = 1500) {
	const copied = writable(false);
	let timeout: ReturnType<typeof setTimeout>;
	let version = 0;
	let pending = false;

	function reset() {
		version++;
		pending = false;
		clearTimeout(timeout);
		copied.set(false);
	}

	async function run(write: () => boolean | Promise<boolean>) {
		if (pending) return;
		pending = true;
		const attempt = version;
		try {
			const success = await write();
			if (attempt !== version) return;
			clearTimeout(timeout);
			copied.set(success);
			if (success) timeout = setTimeout(() => copied.set(false), duration);
		} catch {
			if (attempt === version) reset();
		} finally {
			if (attempt === version) pending = false;
		}
	}

	return { copied: { subscribe: copied.subscribe }, run, reset };
}

export function useCopyFeedback() {
	const feedback = createCopyFeedback();
	onDestroy(feedback.reset);
	return feedback;
}
