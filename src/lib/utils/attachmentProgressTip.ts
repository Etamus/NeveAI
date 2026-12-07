import tippy, { type Instance } from 'tippy.js';

export function progressLabel(file: any, t: (key: string) => string) {
	if (file?.status !== 'uploading' || file.progress >= 100) return '';
	return file.progress == null ? t('Uploading...') : `${file.progress}%`;
}

export function attachmentProgressTip(node: HTMLElement, content: string) {
	let tip: Instance | undefined;
	function update(value: string) {
		if (!value) {
			tip?.destroy();
			tip = undefined;
		} else if (tip) tip.setContent(value);
		else tip = tippy(node, { content: value, theme: 'dark', arrow: false, offset: [0, 4], allowHTML: false });
	}
	update(content);
	return { update, destroy: () => tip?.destroy() };
}
