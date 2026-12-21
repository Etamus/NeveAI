<script lang="ts">
	import { decode } from 'html-entities';
	import { getContext } from 'svelte';
	const i18n = getContext('i18n');

	import { downloadChatFile } from '$lib/utils/chatFileSave';

	import { marked, type Token } from 'marked';
	import { hasClosedCodeFence } from '$lib/utils/marked/streaming-display';
	import { copyToClipboard, unescapeHtml } from '$lib/utils';

	import { NEVEAI_BASE_URL } from '$lib/constants';
	import { settings } from '$lib/stores';

	import CodeBlock from '$lib/components/chat/Messages/CodeBlock.svelte';
	import MarkdownInlineTokens from '$lib/components/chat/Messages/Markdown/MarkdownInlineTokens.svelte';
	import KatexRenderer from './KatexRenderer.svelte';
	import AlertRenderer, { alertComponent } from './AlertRenderer.svelte';
	import Collapsible from '$lib/components/common/Collapsible.svelte';
	import ToolCallDisplay from '$lib/components/common/ToolCallDisplay.svelte';
	import Tooltip from '$lib/components/common/Tooltip.svelte';

	import HtmlToken from './HTMLToken.svelte';
	import CopyButton from '$lib/components/common/CopyButton.svelte';

	export let id: string;
	export let tokens: Token[];
	export let top = true;
	export let attributes: Record<string, any> = {};
	export let sourceIds = [];

	export let done = true;
	export let streaming = !done;

	export let save = false;
	export let preview = false;

	export let paragraphTag = 'p';

	export let editCodeBlock = true;
	export let topPadding = false;

	export let onSave: (value: any) => void = () => {};
	export let onUpdate: (value: any) => void = () => {};
	export let onPreview: (value: any, language?: string) => void = () => {};

	export let onTaskClick: Function = () => {};
	export let onSourceClick: Function = () => {};

	/**
	 * Normalize code fence language: extract just the language name.
	 * Some LLMs output ```html<html> (no newline), making lang="html<html>".
	 * This extracts just "html" by trimming at the first non-alphanumeric char
	 * (except - + # which are valid in lang names like c++, c#, objective-c).
	 */
	const normalizeLang = (lang: string): string => {
		if (!lang) return '';
		const match = lang.match(/^[\w+#.-]+/);
		return match ? match[0] : lang;
	};

	/**
	 * Fix code content from malformed LLM fences.
	 * 1. If lang has overflow (e.g. "html<html>"), prepend the overflow to code
	 *    since marked consumed it as part of the language string.
	 * 2. Strip trailing ``` that is a malformed closing fence
	 *    (LLM put closing fence on the same line as code, not its own line).
	 */
	const normalizeCode = (lang: string, code: string): string => {
		// 1. Extract overflow from original lang and prepend to code
		// e.g. lang="html<html>" → overflow="<html>", prepend with newline
		if (lang) {
			const match = lang.match(/^[\w+#.-]+/);
			if (match && match[0].length < lang.length) {
				const overflow = lang.slice(match[0].length);
				if (!/^\s/.test(overflow) || /^\s*</.test(overflow)) code = overflow + '\n' + code;
			}
		}
		// 2. Strip trailing ``` that is a malformed closing fence
		// Only when preceded by non-backtick content on the same line
		code = code.replace(/([^`\n])```\s*$/, '$1');
		return code;
	};

	const headerComponent = (depth: number) => {
		return 'h' + depth;
	};

	const exportTableToCSVHandler = (token, tokenIdx = 0) => {
		console.log('Exporting table to CSV');

		// Extract header row text, decode HTML entities, and escape for CSV.
		const header = token.header.map(
			(headerCell) => `"${decode(headerCell.text).replace(/"/g, '""')}"`
		);

		// Create an array for rows that will hold the mapped cell text.
		const rows = token.rows.map((row) =>
			row.map((cell) => {
				// Map tokens into a single text
				const cellContent = cell.tokens.map((token) => token.text).join('');
				// Decode HTML entities and escape double quotes, wrap in double quotes
				return `"${decode(cellContent).replace(/"/g, '""')}"`;
			})
		);

		// Combine header and rows
		const csvData = [header, ...rows];

		// Join the rows using commas (,) as the separator and rows using newline (\n).
		const csvContent = csvData.map((row) => row.join(',')).join('\n');

		// Log rows and CSV content to ensure everything is correct.
		console.log(csvData);
		console.log(csvContent);

		// To handle Unicode characters, you need to prefix the data with a BOM:
		const bom = '\uFEFF'; // BOM for UTF-8

		// Create a new Blob prefixed with the BOM to ensure proper Unicode encoding.
		const blob = new Blob([bom + csvContent], { type: 'text/csv;charset=UTF-8' });
		void downloadChatFile(`table-${id}-${tokenIdx}.csv`, () => blob);
	};
</script>

<!-- {JSON.stringify(tokens)} -->
{#each tokens as token, tokenIdx (tokenIdx)}
	{#if token.type === 'hr'}
		<hr class=" border-gray-100/30 dark:border-gray-850/30" />
	{:else if token.type === 'heading'}
		<svelte:element this={headerComponent(token.depth)} dir="auto" class:chat-primary-heading={token.depth === 1}>
			<MarkdownInlineTokens
				id={`${id}-${tokenIdx}-h`}
				tokens={token.tokens}
				{done}
				{sourceIds}
				{onSourceClick}
			/>
		</svelte:element>
	{:else if token.type === 'code'}
		{#if token.codeBlockStyle !== 'indented'}
			<CodeBlock
				id={`${id}-${tokenIdx}`}
				collapsed={$settings?.collapseCodeBlocks ?? false}
				{token}
				liveFence={streaming && (token.unfencedHtml ? !token.complete : !hasClosedCodeFence(token.raw ?? ''))}
				lang={normalizeLang(token?.lang ?? '')}
				code={token.unfencedHtml ? token.text : normalizeCode(token?.lang ?? '', token?.text ?? '')}
				{attributes}
				{save}
				{preview}
				edit={editCodeBlock}
				stickyButtonsClassName={topPadding ? 'top-0' : 'top-0'}
				onSave={(value) => {
					onSave({
						raw: token.raw,
						oldContent: token.text,
						newContent: value
					});
				}}
				{onUpdate}
				{onPreview}
			/>
		{:else}
			{token.text}
		{/if}
	{:else if token.type === 'table'}
		<div class="table-frame relative w-full mb-2">
			<div class="markdown-table scrollbar-hidden relative overflow-x-auto max-w-full rounded-xl border border-gray-200 dark:border-gray-800">
				<table
					class="w-full text-sm text-start text-gray-500 dark:text-gray-400 max-w-full !my-0"
					style={`table-layout: fixed; min-width: max(100%, ${token.header.length * 7.5}rem);`}
					dir="auto"
				>
					<thead
						class="text-xs font-semibold text-gray-700 bg-gray-100 dark:bg-gray-900 dark:text-gray-300 border-none"
					>
						<tr class="">
							{#each token.header as header, headerIdx}
								<th
									scope="col"
									class="px-2.5! py-2! cursor-pointer border-b border-gray-100! dark:border-gray-800!"
									style={token.align[headerIdx] ? `text-align: ${token.align[headerIdx]}` : ''}
								>
									<div class="gap-1.5 text-start">
										<div class="shrink-0 break-normal [overflow-wrap:anywhere]">
											<MarkdownInlineTokens
												id={`${id}-${tokenIdx}-header-${headerIdx}`}
												tokens={header.tokens}
												{done}
												{sourceIds}
												{onSourceClick}
											/>
										</div>
									</div>
								</th>
							{/each}
						</tr>
					</thead>
					<tbody>
						{#each token.rows as row, rowIdx}
							<tr class="bg-white dark:bg-gray-950 text-sm hover:bg-gray-50 dark:hover:bg-gray-900/60 transition-colors">
								{#each row ?? [] as cell, cellIdx}
									<td
										class="px-3! py-2! align-top text-gray-900 dark:text-white w-max {token.rows.length -
											1 ===
										rowIdx
											? ''
											: 'border-b border-gray-50! dark:border-gray-850!'}"
										style={token.align[cellIdx] ? `text-align: ${token.align[cellIdx]}` : ''}
									>
									<div class="break-normal [overflow-wrap:anywhere]">
											<MarkdownInlineTokens
												id={`${id}-${tokenIdx}-row-${rowIdx}-${cellIdx}`}
												tokens={cell.tokens}
												{done}
												{sourceIds}
												{onSourceClick}
											/>
										</div>
									</td>
								{/each}
							</tr>
						{/each}
					</tbody>
				</table>
			</div>

			<div class="table-actions absolute top-1 right-1.5 z-20 flex gap-0.5">
				<CopyButton iconClass="size-3.5" strokeWidth="1.5" stopClick
					className="p-1 rounded-lg bg-transparent text-gray-500 dark:text-gray-400 hover:bg-gray-200 dark:hover:bg-gray-700 transition"
					write={() => copyToClipboard(token.raw.trim(), null, $settings?.copyFormatted ?? false)} />

				<Tooltip content={$i18n.t('Export to CSV')}>
					<button
						aria-label={$i18n.t('Export to CSV')}
						class="p-1 rounded-lg bg-transparent text-gray-500 dark:text-gray-400 hover:bg-gray-200 dark:hover:bg-gray-700 transition"
						on:click={(e) => {
							e.stopPropagation();
							exportTableToCSVHandler(token, tokenIdx);
						}}
					>
						<svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="2" stroke="currentColor" class="size-3.5">
							<path stroke-linecap="round" stroke-linejoin="round" d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2M7 11l5 5 5-5M12 4v12" />
						</svg>
					</button>
				</Tooltip>
			</div>
		</div>
	{:else if token.type === 'blockquote'}
		{@const alert = alertComponent(token)}
		{#if alert}
			<AlertRenderer {token} {alert} />
		{:else}
			<blockquote dir="auto">
				<svelte:self
					id={`${id}-${tokenIdx}`}
					{streaming}
					tokens={token.tokens}
					{attributes}
					{done}
					{editCodeBlock}
					{onTaskClick}
					{sourceIds}
					{onSourceClick}
				/>
			</blockquote>
		{/if}
	{:else if token.type === 'list'}
		{#if token.ordered}
			<ol start={token.start || 1} dir="auto">
				{#each token.items as item, itemIdx}
					<li class="text-start">
						{#if item?.task}
							<input
								class=" translate-y-[1px] -translate-x-1"
								type="checkbox"
								checked={item.checked}
								on:change={(e) => {
									onTaskClick({
										id: id,
										token: token,
										tokenIdx: tokenIdx,
										item: item,
										itemIdx: itemIdx,
									checked: (e.currentTarget as HTMLInputElement).checked
									});
								}}
							/>
						{/if}

						<svelte:self
							id={`${id}-${tokenIdx}-${itemIdx}`}
							{streaming}
							tokens={item.tokens}
							top={token.loose}
							{attributes}
							{done}
							{editCodeBlock}
							{onTaskClick}
							{sourceIds}
							{onSourceClick}
						/>
					</li>
				{/each}
			</ol>
		{:else}
			<ul dir="auto" class="">
				{#each token.items as item, itemIdx}
					<li class="text-start {item?.task ? 'flex -translate-x-6.5 gap-3 ' : ''}">
						{#if item?.task}
							<input
								class=""
								type="checkbox"
								checked={item.checked}
								on:change={(e) => {
									onTaskClick({
										id: id,
										token: token,
										tokenIdx: tokenIdx,
										item: item,
										itemIdx: itemIdx,
									checked: (e.currentTarget as HTMLInputElement).checked
									});
								}}
							/>

							<div>
								<svelte:self
									id={`${id}-${tokenIdx}-${itemIdx}`}
									{streaming}
									tokens={item.tokens}
									top={token.loose}
									{attributes}
									{done}
									{editCodeBlock}
									{onTaskClick}
									{sourceIds}
									{onSourceClick}
								/>
							</div>
						{:else}
							<svelte:self
								id={`${id}-${tokenIdx}-${itemIdx}`}
								{streaming}
								tokens={item.tokens}
								top={token.loose}
								{attributes}
								{done}
								{editCodeBlock}
								{onTaskClick}
								{sourceIds}
								{onSourceClick}
							/>
						{/if}
					</li>
				{/each}
			</ul>
		{/if}
	{:else if token.type === 'details'}
		{@const decoded = decode(token.text || '')}
		{@const reasoning = token.attributes?.type === 'reasoning'}
		{@const textContent = reasoning ? decoded : decoded.replace(/<summary>.*?<\/summary>/gi, '').trim()}

		{#if token?.attributes?.type === 'tool_calls'}
			<!-- Tool calls have dedicated handling with ToolCallDisplay component -->
			<ToolCallDisplay
				id={`${id}-${tokenIdx}-tc`}
				attributes={token.attributes}
				open={false}
				className="w-full space-y-1"
			/>
		{:else}
			<Collapsible
				id={reasoning ? `${id}-${tokenIdx}-reasoning` : ''}
				title={token.summary}
				open={textContent.length > 0 ? ($settings?.expandDetails ?? false) : false}
				disabled={reasoning ? !/[^>\s]/.test(textContent) : textContent.length === 0}
				attributes={token?.attributes}
				className="w-full space-y-1"
			>
				<div class=" mb-1.5" slot="content">
					{#if reasoning}
						<div dir="auto" class="whitespace-pre-wrap [overflow-wrap:anywhere]">{textContent.replace(/^>(?: |(?=$))/gm, '')}</div>
					{:else if textContent.length > 0}
						<svelte:self
							id={`${id}-${tokenIdx}-d`}
							{streaming}
							tokens={marked.lexer(decoded)}
							attributes={token?.attributes}
							{done}
							{editCodeBlock}
							{onTaskClick}
							{sourceIds}
							{onSourceClick}
						/>
					{/if}
				</div>
			</Collapsible>
		{/if}
	{:else if token.type === 'html'}
		<HtmlToken {id} {token} />
	{:else if token.type === 'iframe'}
		<iframe
			src="{NEVEAI_BASE_URL}/api/v1/files/{token.fileId}/content"
			title={token.fileId}
			width="100%"
			frameborder="0"
			on:load={(e) => {
				try {
					const iframe = e.currentTarget as HTMLIFrameElement;
					iframe.style.height = iframe.contentWindow!.document.body.scrollHeight + 20 + 'px';
				} catch {}
			}}
		></iframe>
	{:else if token.type === 'paragraph'}
		{#if paragraphTag == 'span'}
			<span dir="auto">
				<MarkdownInlineTokens
					id={`${id}-${tokenIdx}-p`}
					tokens={token.tokens ?? []}
					{done}
					{sourceIds}
					{onSourceClick}
				/>
			</span>
		{:else}
			<p dir="auto">
				<MarkdownInlineTokens
					id={`${id}-${tokenIdx}-p`}
					tokens={token.tokens ?? []}
					{done}
					{sourceIds}
					{onSourceClick}
				/>
			</p>
		{/if}
	{:else if token.type === 'text'}
		{#if top}
			<p>
				{#if (token as any).tokens}
					<MarkdownInlineTokens
						id={`${id}-${tokenIdx}-t`}
						tokens={(token as any).tokens}
						{done}
						{sourceIds}
						{onSourceClick}
					/>
				{:else}
					{unescapeHtml(token.text)}
				{/if}
			</p>
		{:else if (token as any).tokens}
			<MarkdownInlineTokens
				id={`${id}-${tokenIdx}-p`}
				tokens={(token as any).tokens ?? []}
				{done}
				{sourceIds}
				{onSourceClick}
			/>
		{:else}
			{unescapeHtml(token.text)}
		{/if}
	{:else if token.type === 'inlineKatex'}
		{#if token.text}
			<KatexRenderer content={token.text} displayMode={token?.displayMode ?? false} />
		{/if}
	{:else if token.type === 'blockKatex'}
		{#if token.text}
			<KatexRenderer content={token.text} displayMode={token?.displayMode ?? false} />
		{/if}
	{:else if token.type === 'space'}
		<div class="my-2" />
	{:else}
		{console.log('Unknown token', token)}
	{/if}
{/each}

<style>
	@media (hover: hover) {
		.table-frame:not(:hover) > .table-actions:not(:has(:focus-visible)) {
			opacity: 0;
			pointer-events: none;
		}
	}
	.chat-primary-heading {
		font-size: 1.5em;
		line-height: 1.35;
	}
</style>
