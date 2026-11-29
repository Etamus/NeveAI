<script lang="ts">
	export let className = 'size-4';
	export let strokeWidth = '1.5';
	export let showPlay = true;
</script>

<svg
	xmlns="http://www.w3.org/2000/svg"
	viewBox="0 0 24 24"
	fill="none"
	stroke="currentColor"
	stroke-width={strokeWidth}
	stroke-linecap="round"
	stroke-linejoin="round"
	class={className}
	aria-hidden="true"
>
	<path d="M3 8h18" />
	<path d="M4 4h16a1 1 0 0 1 1 1v15a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Z" />
	<path d="m8 4-3 4" />
	<path d="m14 4-3 4" />
	<path d="m20 4-3 4" />
	{#if showPlay}<path d="m10 12 5 3-5 3Z" />{/if}
</svg>
