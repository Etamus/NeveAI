import hljs from './chatSyntaxHighlighter';

self.onmessage = ({ data }: MessageEvent<{ code: string; language?: string }>) => {
	try {
		self.postMessage(data.language
			? hljs.highlight(data.code, { language: data.language, ignoreIllegals: true }).value
			: hljs.highlightAuto(data.code).value);
	}
	catch { self.postMessage(null); }
};
