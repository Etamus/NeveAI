export const setTextScale = (scale) => {
	if (typeof document === 'undefined') {
		return;
	}

	const parsed = Number(scale);
	const value = parsed >= 0.5 && parsed <= 3 ? String(parsed) : '1.15';
	document.documentElement.style.setProperty('--app-text-scale', value);
	try { localStorage.setItem('neveai.text-scale', value); } catch {}
};
