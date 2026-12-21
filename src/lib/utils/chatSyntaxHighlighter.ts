import hljs, { type LanguageFn } from 'highlight.js';
import javascript from 'highlight.js/lib/languages/javascript';
import typescript from 'highlight.js/lib/languages/typescript';

const requireJsxTagBoundary = (factory: LanguageFn): LanguageFn => (api) => {
	const language = factory(api);
	for (const context of language.contains) {
		for (const mode of context.contains ?? []) {
			if (typeof mode !== 'object' || mode.subLanguage !== 'xml') continue;
			for (const variant of mode.variants ?? []) {
				const onBegin = variant['on:begin'];
				if (!onBegin) continue;
				variant['on:begin'] = (match, response) => {
					const next = match.input[match.index + match[0].length];
					// A tag name cannot be followed by a JS operator. Otherwise an
					// expression such as counter++<LIMIT*2 can consume the rest as XML.
					if (next && !/[\s/>{-]/.test(next)) response.ignoreMatch();
					else onBegin(match, response);
				};
			}
		}
	}
	return language;
};

hljs.registerLanguage('javascript', requireJsxTagBoundary(javascript));
hljs.registerLanguage('typescript', requireJsxTagBoundary(typescript));

export default hljs;
