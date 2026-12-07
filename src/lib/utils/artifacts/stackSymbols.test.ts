import { expect, it } from 'vitest';
import { artifactStackSymbols, boundedStackSymbols } from './stackSymbols';

it('retains local call order and omits external URLs, anonymous frames, and duplicates', () => {
	expect(artifactStackSymbols("TypeError: boom\n    at Scene.updatePlayer (blob:null/id:1:27)\n    at loop (blob:null/id:8:2)\n    at loop (blob:null/id:8:2)\n    at external (https://example.test/script.js:1:2)\n    at blob:null/id:2:91")).toEqual(['updatePlayer','loop']);
	expect(artifactStackSymbols('step@blob:null/id:9:2')).toEqual(['step']);
	expect(artifactStackSymbols(null)).toEqual([]);
});

it('does not accept unbounded data or arbitrary text from the preview', () => {
	expect(boundedStackSymbols(['this.run','invalid\ncontent','a'.repeat(81),'$loop','fifth'])).toEqual(['$loop']);
	expect(boundedStackSymbols('hello')).toEqual([]);
});
