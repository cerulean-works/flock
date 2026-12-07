<script lang="ts">
	import { Spark } from '@cerulean-works/ui';
	import type { Snippet } from 'svelte';
	import { sparkPoints, type Curve } from '#lib/home/curves.ts';
	import { formatNumber, formatStep } from '#lib/utils.ts';

	interface Props {
		curve: Curve;
		/** Hover reads a point off the curve. */
		interactive?: boolean;
		/** A dot on the latest point. */
		dot?: boolean;
		/** By the dot, in the room the flattening curve leaves: above it, or under it when the
		 * curve ends high. */
		end?: Snippet;
		class?: string;
	}

	let { curve, interactive = false, dot = false, end, class: className }: Props = $props();

	let H = $state(40);

	// Each point with the least and greatest value of the rows it stands for (D248).
	const points = $derived(sparkPoints(curve));
	// Like the chart's raw lines, the line reaches up and down each point's envelope, so a spike
	// between sampled points still shows: a sampled curve gives the spark four values a point.
	const sampled = $derived(points.some(([, y, lo, hi]) => lo < y || hi > y));
	const values = $derived(
		sampled ? points.flatMap(([, y, lo, hi]) => [y, hi, lo, y]) : points.map((p) => p[1])
	);

	const last = $derived(points.at(-1) ?? null);
	// Where the library's spark ends, in px from the top: it spans its least to greatest value.
	const lastY = $derived.by(() => {
		if (!last) return 0;
		const lo = Math.min(...values);
		const hi = Math.max(...values);
		return hi > lo ? (1 - (last[1] - lo) / (hi - lo)) * H : H / 2;
	});
	/** Room above the end for its label; else it goes under. */
	const endAbove = $derived(lastY > 44);

	/** The point under the pointer, and how far along the width it sits (0 to 1). */
	let at = $state<{ point: number; along: number } | null>(null);
	function onpointermove(e: PointerEvent) {
		if (!points.length) return;
		const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
		const along = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
		const point = Math.round(along * (points.length - 1));
		at = { point, along: points.length > 1 ? point / (points.length - 1) : 0.5 };
	}
	const hovered = $derived(at == null ? null : points[at.point]);
</script>

<!-- A curve with no axes or grid (H7), drawn by the library's Spark: the shape is what's read
     here; the run's chart has the numbers. Around it, what the library's has no prop for: a
     reading on hover, and a label by the curve's end. -->
<div
	class={['relative', className]}
	bind:clientHeight={H}
	role={interactive ? 'img' : 'presentation'}
	onpointermove={interactive ? onpointermove : undefined}
	onpointerleave={interactive ? () => (at = null) : undefined}
>
	<Spark {values} {dot} class="absolute inset-0 h-full" />
	{#if end && last}
		<span
			class="end-halo pointer-events-none absolute right-0 text-right leading-tight"
			style:bottom={endAbove ? `${H - lastY + 10}px` : undefined}
			style:top={endAbove ? undefined : `${lastY + 10}px`}
			class:opacity-0={hovered != null}
		>
			{@render end()}
		</span>
	{/if}
	{#if hovered && at}
		<span
			class="pointer-events-none absolute inset-y-0 w-px bg-divider"
			style:left="{at.along * 100}%"
		></span>
		<span
			class="pointer-events-none absolute top-0 rounded-xs bg-popover px-1.5 py-0.5 text-micro whitespace-nowrap tabular-nums ring-1 ring-divider"
			style:left="{at.along * 100}%"
			style:transform="translateX({at.along > 0.5 ? '-105%' : '5%'})"
		>
			<span class="text-muted-foreground">{formatStep(hovered[0])}</span>
			{formatNumber(hovered[1])}
		</span>
	{/if}
</div>

<style>
	/* The end's reading over a curve that runs through it: outlined in the tile's colour, so the
	   line breaks around the text instead of striking it. */
	.end-halo :global(*) {
		-webkit-text-stroke: 4px var(--card);
		paint-order: stroke fill;
	}
</style>
