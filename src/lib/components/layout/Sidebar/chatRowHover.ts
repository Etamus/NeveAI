const rows = new WeakMap<HTMLElement, (over: boolean) => void>();

export function chatHoverRow(node: HTMLElement, setHover: (over: boolean) => void) {
	rows.set(node, setHover);
	return { destroy: () => rows.delete(node) };
}

export function trackChatHover(list: HTMLElement) {
	let current: HTMLElement | null = null;
	let point: { x: number; y: number } | undefined;
	function hit(target: EventTarget | null) {
		const row = target instanceof Element ? target.closest<HTMLElement>('[data-sidebar-chat-row]') : null;
		const next = row && list.contains(row) ? row : null;
		if (next === current) return;
		if (current) rows.get(current)?.(false);
		current = next;
		if (next) rows.get(next)?.(true);
	}
	function leave() { point = undefined; hit(null); }
	function move(event: PointerEvent) {
		if (event.pointerType === 'touch') { leave(); return; }
		point = { x: event.clientX, y: event.clientY };
		hit(event.target);
	}
	function scroll() {
		// Chromium may retain the old native :hover during wheel or inertial scrolling.
		if (point) hit(list.ownerDocument.elementFromPoint(point.x, point.y));
	}
	list.addEventListener('pointerover', move);
	list.addEventListener('pointermove', move);
	list.addEventListener('pointerleave', leave);
	list.addEventListener('pointercancel', leave);
	list.addEventListener('scroll', scroll, { passive: true });
	return { destroy() {
		list.removeEventListener('pointerover', move);
		list.removeEventListener('pointermove', move);
		list.removeEventListener('pointerleave', leave);
		list.removeEventListener('pointercancel', leave);
		list.removeEventListener('scroll', scroll);
		leave();
	} };
}
