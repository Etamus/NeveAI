export function alignMacModelChevron(node: HTMLElement, label: string) {
	const context = document.createElement('canvas').getContext('2d');
	if (!context) return;

	const align = () => {
		const style = getComputedStyle(node);
		context.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
		const { actualBoundingBoxAscent: ascent, actualBoundingBoxDescent: descent } =
			context.measureText(label.trim());
		if (ascent || descent) {
			node.style.setProperty('--macos-model-chevron-center', `${(ascent - descent) / 2}px`);
		} else {
			node.style.removeProperty('--macos-model-chevron-center');
		}
	};

	const observer = new ResizeObserver(align);
	observer.observe(node);
	document.fonts.addEventListener('loadingdone', align);

	return {
		update(next: string) {
			label = next;
			align();
		},
		destroy() {
			observer.disconnect();
			document.fonts.removeEventListener('loadingdone', align);
		}
	};
}
