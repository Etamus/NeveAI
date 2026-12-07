<script lang="ts">
	export let level: number;
	export let max: number;
	export let label: string;
	export let valueText: string;
	export let animated = false;
	export let accentMaximum = false;
	export let choose: (value: number) => void;
</script>

<div
	class="effort-track"
	class:speculative-flow={animated && level > 0}
	class:maximum={accentMaximum && level === max}
	style="--effort-progress: {(level / max) * 100}%; --effort-fraction: {level / max}"
>
	{#if animated && level > 0}
		<!-- Start the complete particle set together when its count changes. -->
		{#key level}
			<div class="effort-fluid" aria-hidden="true">
				{#each Array(level + 1) as _, index}
					<span style="--particle-phase: {0.1 + index / (level + 1)}"></span>
				{/each}
			</div>
		{/key}
	{/if}
	<div class="effort-dots" aria-hidden="true">
		{#each Array(max + 1) as _, index}
			<span class:active={index <= level}></span>
		{/each}
	</div>
	<input
		type="range"
		min="0"
		{max}
		step="1"
		value={level}
		aria-label={label}
		aria-valuetext={valueText}
		on:input={(e) => choose(Number(e.currentTarget.value))}
	/>
</div>

<style>
	.effort-track {
		position: relative;
		height: 26px;
		border-radius: 999px;
		border: 1px solid rgb(229 231 235);
		background: linear-gradient(
			to right,
			rgb(59 130 246) var(--effort-progress),
			rgb(247 247 247) var(--effort-progress)
		);
	}
	:global(.dark) .effort-track {
		border-color: rgb(64 64 64);
		background: linear-gradient(
			to right,
			rgb(37 99 235) var(--effort-progress),
			rgb(52 52 52) var(--effort-progress)
		);
	}
	.effort-dots {
		position: absolute;
		z-index: 1;
		inset: 0;
		padding-inline: 11px;
		border-radius: inherit;
		overflow: hidden;
		container-type: inline-size;
		display: flex;
		align-items: center;
		justify-content: space-between;
		pointer-events: none;
	}
	.effort-track.maximum, :global(.dark) .effort-track.maximum {
		background: linear-gradient(to right, rgb(37 99 235) 54%, rgb(139 92 246) 100%);
	}
	.effort-track.maximum input::-webkit-slider-thumb { border-color: #8b5cf6; }
	.effort-track.maximum input::-moz-range-thumb { border-color: #8b5cf6; }
	.effort-dots span {
		width: 4px;
		height: 4px;
		background: rgb(156 163 175 / 0.5);
		border-radius: 50%;
	}
	.effort-dots span.active {
		background: rgb(240 249 250 / 0.45);
	}
	:global(.dark) .effort-dots span {
		background: rgb(156 163 175 / 0.4);
	}
	:global(.dark) .effort-dots span.active {
		background: rgb(240 249 250 / 0.35);
	}
	.speculative-flow .effort-dots span.active { opacity: 0; }
	.effort-fluid {
		--particle-duration: 0.66s;
		position: absolute;
		inset: 0 auto 0 0;
		width: calc(var(--effort-progress) - 24px * var(--effort-fraction));
		border-radius: 999px 0 0 999px;
		overflow: hidden;
		contain: paint;
		container-type: inline-size;
		pointer-events: none;
	}
	.effort-fluid span {
		position: absolute;
		left: 100%;
		top: calc(50% - 2px);
		width: 4px;
		height: 4px;
		border-radius: 50%;
		background: rgb(224 242 254);
		animation: effort-exhaust var(--particle-duration) linear infinite;
		animation-delay: calc(-1 * var(--particle-duration) * var(--particle-phase));
		will-change: transform, opacity;
	}
	@keyframes effort-exhaust {
		0% { transform: translate(-2px, 0); opacity: 0; }
		12% { opacity: 0.5; }
		78% { opacity: 0.4; }
		100% { transform: translate(calc(-96cqw - 2px), 0); opacity: 0; }
	}
	input {
		position: absolute;
		z-index: 2;
		inset: 0;
		width: 100%;
		margin: 0;
		background: transparent;
		appearance: none;
		cursor: pointer;
		border-radius: inherit;
	}
	input::-webkit-slider-runnable-track {
		height: 24px;
		background: transparent;
	}
	input::-webkit-slider-thumb {
		appearance: none;
		width: 24px;
		height: 24px;
		border: 2px solid rgb(59 130 246);
		border-radius: 50%;
		background: white;
	}
	input::-moz-range-track {
		height: 24px;
		background: transparent;
	}
	input::-moz-range-thumb {
		width: 20px;
		height: 20px;
		border: 2px solid rgb(59 130 246);
		border-radius: 50%;
		background: white;
	}
	:global(.dark) input::-webkit-slider-thumb {
		border-color: rgb(37 99 235);
	}
	:global(.dark) input::-moz-range-thumb {
		border-color: rgb(37 99 235);
	}
	input:focus-visible {
		outline: 2px solid rgb(59 130 246);
		outline-offset: 3px;
	}
	@media (prefers-reduced-motion: reduce) {
		.effort-fluid {
			--particle-duration: 1.2s;
		}
	}
</style>
