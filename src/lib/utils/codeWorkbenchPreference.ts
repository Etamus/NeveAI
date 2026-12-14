import { browser } from '$app/environment';
import { writable } from 'svelte/store';

const key = 'neveai.code-workbench';
function read() {
	try { return browser && localStorage.getItem(key) === 'true'; } catch { return false; }
}
const enabled = writable(read());
export const codeWorkbench = { subscribe: enabled.subscribe };
export function setCodeWorkbench(value: boolean) {
	try { if (browser) localStorage.setItem(key, String(value)); } catch {}
	enabled.set(value);
}
if (browser) window.addEventListener('storage', (event) => {
	if (event.key === key || event.key === null) enabled.set(read());
});
