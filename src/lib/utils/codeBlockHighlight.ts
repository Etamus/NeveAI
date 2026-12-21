import hljs from './chatSyntaxHighlighter';

// One-entry cache per block; never retain code from other chats globally.
export function createCodeBlockHighlighter() {
	let previousCode: string | undefined;
	let previousLanguage: string | undefined;
	let html: string | null = null;
	return (code: string, language: string) => {
		if (code === previousCode && language === previousLanguage) return html;
		const known = hljs.getLanguage(language);
		html = known ? hljs.highlight(code, { language, ignoreIllegals: true }).value : null;
		previousCode = code;
		previousLanguage = language;
		return html;
	};
}

type Job = { code: string; language?: string; deliver: ((html: string | null) => void) | null };
const queue = new Set<Job>();
let active: Job | undefined;
let worker: Worker | undefined;
let idle: ReturnType<typeof setTimeout>;
function drain() {
	if (active || !queue.size) return;
	clearTimeout(idle);
	const job = queue.values().next().value!;
	queue.delete(job);
	try {
		worker ??= new Worker(new URL('./autoHighlight.worker.ts', import.meta.url), { type: 'module' });
		active = job;
		worker.onmessage = ({ data }) => {
			active = undefined;
			job.deliver?.(typeof data === 'string' ? data : null);
			idle = setTimeout(() => { worker?.terminate(); worker = undefined; }, 30000);
			drain();
		};
		worker.onerror = () => {
			worker?.terminate(); worker = undefined; active = undefined;
			for (const entry of [job, ...queue]) entry.deliver?.(null);
			queue.clear();
		};
		worker.postMessage({ code: job.code, language: job.language });
	} catch {
		active = undefined;
		for (const entry of [job, ...queue]) entry.deliver?.(null);
		queue.clear();
	}
}

export function detectCodeLanguage(code: string, deliver: (html: string) => void) {
	const job: Job = { code, deliver: (html) => { if (html !== null) deliver(html); } };
	// Streaming revisions coalesce; text is already visible. Bound expensive auto-detection.
	const timer = typeof Worker !== 'undefined' && code && code.length <= 100_000
		? setTimeout(() => { queue.add(job); drain(); }, 160) : undefined;
	return () => { clearTimeout(timer); queue.delete(job); job.deliver = null; };
}

function reconcileColor(parent: Node, source: Node, end: Node | null = null) {
	let cursor = parent.firstChild;
	for (const next of Array.from(source.childNodes)) {
		if (!cursor || cursor === end) {
			parent.insertBefore(next, end);
			continue;
		}
		const following = cursor.nextSibling;
		if (cursor instanceof Text && next instanceof Text) {
			if (cursor.data !== next.data) cursor.data = next.data;
		} else if (cursor instanceof Element && next instanceof Element &&
			cursor.tagName === next.tagName && cursor.className === next.className) {
			reconcileColor(cursor, next);
		} else {
			parent.replaceChild(next, cursor);
		}
		cursor = following;
	}
	while (cursor && cursor !== end) {
		const following = cursor.nextSibling;
		parent.removeChild(cursor);
		cursor = following;
	}
}

type Paint = { code: string; lang: string; live: boolean; html: string | null };

export function paintCodeBlock(node: HTMLElement, state: Paint) {
	const tail = document.createTextNode('');
	const template = document.createElement('template');
	node.append(tail);
	let painted = '', paintedLanguage = '', lastRequest = '', job: Job | undefined;
	let timer: ReturnType<typeof setTimeout> | undefined;
	let stopped = false;
	let quietAfter = 0;
	let waitingColor: { code: string; html: string; lang: string } | undefined;
	const scrollView = node.closest('#messages-container') ?? node.closest('pre');
	const scrolling = () => { quietAfter = performance.now() + 150; };
	let watchingScroll = false;
	function watchScroll(live: boolean) {
		if (live === watchingScroll) return;
		watchingScroll = live;
		if (live) {
			scrollView?.addEventListener('scroll', scrolling, { capture: true, passive: true });
			scrollView?.addEventListener('wheel', scrolling, { capture: true, passive: true });
		} else {
			scrollView?.removeEventListener('scroll', scrolling, true);
			scrollView?.removeEventListener('wheel', scrolling, true);
			quietAfter = 0;
		}
	}
	const paint = (code: string, html: string, lang: string) => {
		template.innerHTML = html;
		reconcileColor(node, template.content, tail);
		template.content.replaceChildren();
		painted = code;
		paintedLanguage = lang;
		tail.data = state.code.slice(code.length);
	};
	const cancel = () => {
		clearTimeout(timer);
		timer = undefined;
		waitingColor = undefined;
		if (job) { queue.delete(job); job.deliver = null; job = undefined; }
	};
	const schedule = () => {
		if (stopped || !state.live || !state.code || job || timer !== undefined || typeof Worker === 'undefined') return;
		const code = state.code.slice(0, 100_000), { lang } = state;
		if (code === lastRequest && !waitingColor) return;
		timer = setTimeout(() => {
			timer = undefined;
			if (performance.now() < quietAfter) { schedule(); return; }
			if (waitingColor) {
				const waiting = waitingColor;
				waitingColor = undefined;
				paint(waiting.code, waiting.html, waiting.lang);
			}
			const snapshot = state.code.slice(0, 100_000);
			if (snapshot === lastRequest) return;
			lastRequest = snapshot;
			job = { code: snapshot, language: hljs.getLanguage(lang) ? lang : undefined, deliver: (html) => {
				job = undefined;
				if (state.live && state.lang === lang && state.code.startsWith(snapshot) && html !== null) {
					// Keep the colored prefix and append text during the gesture. Reconcile the
					// highlight spans only after the nested and outer scrollers stop moving.
					if (performance.now() < quietAfter) waitingColor = { code: snapshot, html, lang };
					else paint(snapshot, html, lang);
				}
				schedule();
			} };
			queue.add(job);
			drain();
		}, Math.max(140, quietAfter - performance.now()));
	};
	const update = (next: Paint) => {
		if (next.lang !== state.lang || next.live !== state.live || !next.code.startsWith(state.code)) {
			cancel();
			lastRequest = '';
		}
		state = next;
		watchScroll(next.live);
		if (!state.live && state.html !== null) paint(state.code, state.html, state.lang);
		else {
			if (state.lang !== paintedLanguage || !state.code.startsWith(painted)) {
				template.content.replaceChildren();
				reconcileColor(node, template.content, tail);
				painted = '';
			}
			tail.data = state.code.slice(painted.length);
			schedule();
		}
	};
	update(state);
	return { update, destroy() { stopped = true; watchScroll(false); cancel(); } };
}
