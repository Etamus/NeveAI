<script lang="ts">
	import fog from '$lib/assets/voice-fog.webp';
	export let level = 0;
</script>

<div data-haru-waveform class="orb" aria-hidden="true" style:--level={level}>
	<img src={fog} alt="" draggable="false" width="192" height="192" />
</div>

<style>
	.orb {
		width:min(9rem, 38%, 28dvh); aspect-ratio:1; border-radius:50%; overflow:hidden;
		transform:scale(calc(1 + .15 * var(--level))); transition:transform 95ms ease-out;
	}
	img { width:100%; height:100%; display:block; }
	@media (prefers-reduced-motion:reduce) { .orb { transform:scale(calc(1 + .035 * var(--level))); } }
</style>
