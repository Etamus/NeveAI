// Installed inside the opaque preview, before any artifact scripts run.
export function installMediaFocus() {
	let focused = false;
	let updateMedia = () => {};
	const media = new Map<HTMLMediaElement, boolean>();
	const prototype = HTMLMediaElement.prototype;
	const muted = Object.getOwnPropertyDescriptor(prototype, 'muted');
	if (muted?.get && muted.set) {
		const read = muted.get;
		const write = muted.set;
		const hold = (element: HTMLMediaElement) => {
			if (focused || media.has(element)) return;
			media.set(element, read.call(element));
			write.call(element, true);
		};
		Object.defineProperty(prototype, 'muted', {
			...muted,
			get(this: HTMLMediaElement) {
				return media.get(this) ?? read.call(this);
			},
			set(this: HTMLMediaElement, value: boolean) {
				if (media.has(this)) media.set(this, Boolean(value));
				else write.call(this, value);
			}
		});
		const playing = new Set<HTMLMediaElement>();
		const watch = (target: HTMLMediaElement) => {
			hold(target);
			if (playing.has(target)) return;
			playing.add(target);
			const forget = () => {
				playing.delete(target);
				target.removeEventListener('pause', forget);
				target.removeEventListener('ended', forget);
			};
			target.addEventListener('pause', forget, { once: true });
			target.addEventListener('ended', forget, { once: true });
			return forget;
		};
		document.addEventListener('play', ({ target }) => {
			if (target instanceof HTMLMediaElement) watch(target);
		}, true);
		// play() also covers detached elements (for example new Audio()).
		const play = prototype.play;
		prototype.play = function () {
			const forget = watch(this);
			const result = play.call(this);
			if (forget) void result.catch(() => { if (this.paused) forget(); });
			return result;
		};
		updateMedia = () => {
			if (focused) {
				for (const [element, wanted] of media) write.call(element, wanted);
				media.clear();
			} else {
				for (const element of playing) if (!element.paused) hold(element);
			}
		};
	}

	const audioUpdates: Array<() => void> = [];
	const constructors = new Map<typeof AudioContext, typeof AudioContext>();
	const host = window as Window & {
		AudioContext: typeof AudioContext;
		webkitAudioContext?: typeof AudioContext;
	};
	for (const key of ['AudioContext', 'webkitAudioContext'] as const) {
		const Audio = host[key];
		if (!Audio) continue;
		const existing = constructors.get(Audio);
		if (existing) {
			host[key] = existing;
			continue;
		}
		const contexts = new Map<AudioContext, boolean>();
		const resume = Audio.prototype.resume;
		const suspend = Audio.prototype.suspend;
		function apply(context: AudioContext) {
			const running = contexts.get(context);
			if (running && !focused) void suspend.call(context).catch(() => {});
			if (running && focused) {
				contexts.set(context, false);
				void resume.call(context).catch(() => {});
			}
		}
		Audio.prototype.resume = function () {
			if (focused || !contexts.has(this)) return resume.call(this);
			contexts.set(this, true);
			return this.state === 'closed' ? resume.call(this) : Promise.resolve();
		};
		Audio.prototype.suspend = function () {
			if (contexts.has(this)) contexts.set(this, false);
			return suspend.call(this);
		};
		const track = (context: AudioContext) => {
			if (context.state === 'closed') contexts.delete(context);
			else if (!focused && context.state === 'running' && !contexts.get(context)) {
				contexts.set(context, true);
				apply(context);
			}
		};
		const wrapped = new Proxy(Audio, {
			construct(target, args, newTarget) {
				const context: AudioContext = Reflect.construct(target, args, newTarget);
				contexts.set(context, false);
				context.addEventListener('statechange', () => track(context));
				track(context);
				return context;
			}
		});
		constructors.set(Audio, wrapped);
		host[key] = wrapped;
		audioUpdates.push(() => {
			for (const context of contexts.keys()) {
				if (focused) apply(context);
				else track(context);
			}
		});
	}

	return (active: boolean) => {
		if (focused === active) return;
		focused = active;
		updateMedia();
		for (const update of audioUpdates) update();
	};
}
