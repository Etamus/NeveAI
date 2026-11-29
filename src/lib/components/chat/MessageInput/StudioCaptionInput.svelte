<script lang="ts">
	export let value: string;
	export let label: string;
	export let disabled = false;
	export let commit: (text: string) => void;

	const limit = 180;
	const segmenter = new Intl.Segmenter(undefined, { granularity: 'grapheme' });
	let composing = false;
	// Reserve an average-width caption, independent of its contents.
	const alphabet = 'abcdefghijklmnopqrstuvwxyz ';
	const capacitySample = alphabet.repeat(Math.ceil(limit / alphabet.length)).slice(0, limit);

	function syncValue(input: HTMLTextAreaElement, text: string) {
		const update = (next: string) => { if (input.value !== next) input.value = next; };
		update(text);
		return { update };
	}

	function constrainInsertion(event: Event, input: HTMLTextAreaElement, text: string) {
		const start = input.selectionStart, end = input.selectionEnd;
		const prefix = input.value.slice(0,start), suffix = input.value.slice(end);
		const count = (s: string) => Array.from(segmenter.segment(s)).length;
		if (text.length + prefix.length + suffix.length <= limit) return;
		const chars = Array.from(segmenter.segment(text.slice(0,4096)), s => s.segment);
		if (text.length <= 4096 && count(prefix + text + suffix) <= limit) return;
		event.preventDefault();
		const keep = chars.slice(0, Math.max(0,limit-count(prefix+suffix))).join('');
		// A native insertion participates in Ctrl+Z; assigning input.value clears its history.
		if (keep) document.execCommand('insertText', false, keep);
	}

	function limitInput(input: HTMLTextAreaElement) {
		const text = input.value;
		const segments = Array.from(segmenter.segment(text));
		if (segments.length > limit) {
			// Discard the overflow at the insertion, not the text after the caret.
			const end = input.selectionEnd;
			const after = segments.findIndex(s => s.index >= end);
			const boundary = after < 0 ? segments.length : after;
			const first = Math.max(0, boundary - (segments.length - limit));
			const start = segments[first].index;
			const suffix = segments[Math.min(segments.length, first + segments.length - limit)]?.index ?? text.length;
			input.value = text.slice(0, start) + text.slice(suffix);
			input.setSelectionRange(start, start);
		}
	}

	function finish(input: HTMLTextAreaElement) {
		limitInput(input);
		const next = input.value.trim() || value;
		if (input.value !== next) input.value = next;
		if (next !== value) commit(next);
	}
</script>

<div class="cue-editor">
	<span aria-hidden="true" class="cue-measure">{capacitySample}</span>
	<textarea class="cue-field" rows="1" wrap="soft" aria-label={label} use:syncValue={value} maxlength="4096" {disabled}
	on:beforeinput={e => { if (!composing && !e.isComposing && e.cancelable && e.inputType==='insertText' && e.data) constrainInsertion(e,e.currentTarget,e.data); }}
	on:paste={e => { const text=e.clipboardData?.getData('text/plain'); if(text) constrainInsertion(e,e.currentTarget,text.replace(/\r\n?/g,'\n')); }}
	on:compositionstart={() => composing = true}
	on:compositionend={e => { composing = false; limitInput(e.currentTarget); }}
	on:input={e => { if (!composing) limitInput(e.currentTarget); }}
	on:change={e => finish(e.currentTarget)}></textarea>
</div>

<style>
	.cue-editor {position:relative;align-self:start;max-height:100%;min-height:0;min-width:0;overflow:hidden;}
	.cue-field,.cue-measure {display:block;box-sizing:border-box;width:100%;white-space:pre-wrap;word-break:break-all;overflow-wrap:anywhere;padding:8px 10px;border:1px solid transparent;font:inherit;font-family:"Segoe UI",sans-serif;font-size:14px;line-height:1.45;}
	.cue-measure {visibility:hidden;pointer-events:none;}
	.cue-field {position:absolute;inset:0;height:100%;field-sizing:fixed;resize:none;overflow-y:auto;scrollbar-gutter:auto;border-color:color-mix(in srgb,var(--color-gray-200) 45%,transparent);border-radius:6px;background:transparent;color:var(--foreground);}
	:global(.dark) .cue-field {border-color:color-mix(in srgb,var(--color-gray-700) 30%,transparent);}
	.cue-field:focus {outline:none;box-shadow:none;border-color:color-mix(in srgb,var(--color-gray-200) 65%,transparent);}
	:global(.dark) .cue-field:focus {border-color:color-mix(in srgb,var(--color-gray-700) 45%,transparent);}
</style>
