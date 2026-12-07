<script lang="ts">
	export let className = 'size-4';
	export let inward = false;
	export let strokeWidth = '2';
</script>

<svg
	aria-hidden="true"
	xmlns="http://www.w3.org/2000/svg"
	fill="none"
	viewBox="0 0 24 24"
	stroke-width={strokeWidth}
	stroke="currentColor"
	class={className}
>
	<path
		stroke-linecap="round"
		stroke-linejoin="round"
		d={inward ? "M5 14H10V19M19 10H14V5" : "M10 19H5V14M14 5H19V10"}
	/>
</svg>
