import { meshPosterFrame, posterSize } from './meshPosterFrame';

self.onmessage = async ({data}: MessageEvent<Blob>) => {
	try {
		const canvas = new OffscreenCanvas(posterSize, posterSize);
		if (!canvas.getContext('webgl2', {alpha: true, antialias: true})) {
			self.postMessage({fallback: true});
			return;
		}
		const blob = await meshPosterFrame(data, canvas);
		self.postMessage({blob});
	} catch (error) {
		self.postMessage({error: error instanceof Error ? error.message : String(error)});
	}
};
