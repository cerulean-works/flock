<script lang="ts">
	import { Button, Swap, hint } from '@cerulean-works/ui';
	import CurveFace from '#lib/components/home/CurveFace.svelte';
	import Tile from '#lib/components/home/Tile.svelte';
	import { runCurves, type Curve } from '#lib/home/curves.ts';
	import { cycleMetrics, pins, type Pin } from '#lib/home/pins.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { runHref } from '#lib/workspace/url.ts';

	interface Props {
		pin: Pin;
	}

	let { pin }: Props = $props();

	/** Seconds each curve shows before the next, while nobody is looking closely. */
	const DWELL = 6;

	let curves = $state<{ metric: string; curve: Curve }[]>([]);
	let missing = $state(false);
	// The run's curves, read now and on Home's poll while the tab is visible: a live run keeps
	// drawing. The first read picks which curves to step through.
	$effect(() => {
		const { org, project, run, metric } = pin;
		const controller = new AbortController();
		let keys: string[] | undefined;
		const read = () =>
			runCurves(org, project, run, keys, controller.signal)
				.then((series) => {
					keys ??= cycleMetrics(Object.keys(series), metric).filter((k) => series[k]);
					curves = keys.map((k) => ({ metric: k, curve: series[k] })).filter((c) => c.curve);
					missing = !curves.length;
				})
				.catch(() => {
					if (!controller.signal.aborted) missing = true;
				});
		void read();
		const id = setInterval(() => {
			if (document.visibilityState === 'visible') void read();
		}, 30_000);
		return () => {
			clearInterval(id);
			controller.abort();
		};
	});

	// Idle, it steps to the next curve; hovering or focus holds it, and a dot picks one.
	let at = $state(0);
	let held = $state(false);
	$effect(() => {
		if (held || curves.length < 2) return;
		const id = setTimeout(() => (at = (at + 1) % curves.length), DWELL * 1000);
		return () => clearTimeout(id);
	});
	const shown = $derived(curves[at % Math.max(1, curves.length)] ?? null);
</script>

<!-- A pinned run (H7): one of its curves at a time, its latest value, how it moved lately, its
     shape. -->
<Tile
	onpointerenter={() => (held = true)}
	onpointerleave={() => (held = false)}
	onfocusin={() => (held = true)}
	onfocusout={() => (held = false)}
	kind="plot"
	title={pin.label}
	href="{runHref(pin.org, pin.project, pin.run)}?tab=charts"
>
	{#snippet meta()}
		{#if curves.length > 1}
			<span class="flex items-center gap-1 px-1">
				{#each curves as c, i (c.metric)}
					<Button
						variant="ghost"
						class={[
							'size-1.5 rounded-full border-0 p-0',
							i === at % curves.length
								? 'bg-foreground/70 hover:bg-foreground/70'
								: 'bg-foreground/15 hover:bg-foreground/40'
						]}
						aria-label={t('home.showMetric', { metric: c.metric })}
						{@attach hint(c.metric)}
						onclick={() => (at = i)}
					/>
				{/each}
			</span>
		{/if}
		<Button
			variant="quiet"
			size="icon-xs"
			icon="x"
			class="-mr-1 size-5 opacity-0 group-hover/tile:opacity-100 focus-visible:opacity-100"
			aria-label={t('shell.unpin')}
			{@attach hint(t('shell.unpin'))}
			onclick={() => pins.remove(pin)}
		/>
	{/snippet}
	{#if shown}
		<!-- The next curve takes the last one's place in one quick fade: a display that changes by
		     itself should never make a show of it. -->
		<Swap key={shown.metric} duration={180} delay={0} out={120} class="flex-1">
			<CurveFace metric={shown.metric} curve={shown.curve} />
		</Swap>
	{:else if missing}
		<p class="text-small text-muted-foreground">{t('home.notLogged')}</p>
	{/if}
</Tile>
