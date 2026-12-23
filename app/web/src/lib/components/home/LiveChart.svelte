<script lang="ts">
	import { Avatar, hint, swapIn } from '@cerulean-works/ui';
	import { untrack } from 'svelte';
	import Spark from '#lib/components/home/Spark.svelte';
	import Tile from '#lib/components/home/Tile.svelte';
	import { reading, runCurves, type Curve } from '#lib/home/curves.ts';
	import { mainMetric } from '#lib/home/pins.svelte.ts';
	import type { HomeRun } from '#lib/home/runs.ts';
	import { t } from '#lib/i18n/index.ts';
	import { LIVE_STATES } from '#lib/types.ts';
	import { formatNumber } from '#lib/utils.ts';
	import { runHref } from '#lib/workspace/url.ts';

	interface Props {
		/**
		 * The Runs list's runs, in its order (live first), so the pair never sits beside a list it
		 * doesn't match: with one live run or none, finished runs fill the pairs.
		 */
		runs: HomeRun[];
		/** The viewer, named "You" on their own runs. */
		me: number | null;
		/** A row of the Runs list under the pointer (`project/id`): it takes the first place. */
		hovered: string | null;
		/** Told the runs shown now, so the Runs list can light their rows. */
		onshow?: (keys: string[]) => void;
	}

	let { runs, me, hovered, onshow }: Props = $props();

	/** Runs side by side, and seconds a pair shows before the next. */
	const PER = 2;
	const ROTATE = 6;

	const keyOf = (r: HomeRun) => `${r.project}/${r.id}`;
	const isLive = (r: HomeRun) => LIVE_STATES.has(r.state);
	let curves = $state<Record<string, { metric: string; curve: Curve }>>({});
	$effect(() => {
		const list = runs;
		const controller = new AbortController();
		// Every run's curve once; after that only live runs', since an ended run's won't change.
		const readAll = (only: (r: HomeRun) => boolean = () => true) => {
			for (const r of list.filter(only)) {
				const known = untrack(() => curves[keyOf(r)]?.metric);
				runCurves(r.org, r.project, r.id, known ? [known] : undefined, controller.signal)
					.then((series) => {
						const metric = known ?? mainMetric(Object.keys(series));
						if (metric && series[metric]) curves[keyOf(r)] = { metric, curve: series[metric] };
					})
					.catch(() => {});
			}
		};
		readAll();
		const id = setInterval(() => {
			if (document.visibilityState === 'visible') readAll(isLive);
		}, 30_000);
		return () => {
			clearInterval(id);
			controller.abort();
		};
	});

	const ready = $derived(runs.filter((r) => curves[keyOf(r)]));
	const pages = $derived(Math.ceil(ready.length / PER));
	let at = $state(0);
	let held = $state(false);
	$effect(() => {
		if (held || hovered || pages < 2) return;
		const id = setTimeout(() => (at = (at + 1) % pages), ROTATE * 1000);
		return () => clearTimeout(id);
	});
	// The pair on show: wrapping round so the last pair is never one run alone; a hovered row's
	// run takes the first place.
	const pair = $derived.by(() => {
		if (!ready.length) return [];
		const base = Array.from(
			{ length: Math.min(PER, ready.length) },
			(_, k) => ready[((at % pages) * PER + k) % ready.length]
		);
		const h = hovered ? ready.find((r) => keyOf(r) === hovered) : undefined;
		if (!h || base.includes(h)) return base;
		return [h, ...base.filter((r) => r !== h)].slice(0, PER);
	});
	$effect(() => {
		onshow?.(pair.map(keyOf));
	});

	const lower = (metric: string) => /loss|error|perplexity|ppl/i.test(metric);
</script>

<!-- The Runs list's runs, live first, two side by side (Harry), the next pair every few seconds; the rows they are lit in
     Runs, and a hovered row's run comes in first. Each: whose and which on one line with its
     value, then its curve on its own range. -->
<Tile
	kind="plot"
	title={runs.every(isLive) ? t('home.liveRuns') : t('home.recentRuns')}
	bare
	onpointerenter={() => (held = true)}
	onpointerleave={() => (held = false)}
	onfocusin={() => (held = true)}
	onfocusout={() => (held = false)}
>
	<div class="grid min-h-0 flex-1 grid-cols-2 gap-5">
		{#each pair as run (keyOf(run))}
			{@const c = curves[keyOf(run)]}
			{@const r = reading(c.curve)}
			{@const good =
				r.delta == null || r.delta === 0 ? null : lower(c.metric) ? r.delta < 0 : r.delta > 0}
			<a
				href="{runHref(run.org, run.project, run.id)}?tab=charts"
				class="flex min-w-0 flex-col"
				in:swapIn={{ duration: 180, delay: 0 }}
				{@attach hint(
					`${run.owner?.id === me ? t('home.you') : (run.owner?.name ?? '')} · ${run.project} · ${c.metric}`
				)}
			>
				<!-- The name has the line to itself; the reading sits by the curve's end (Harry). -->
				<span class="flex min-w-0 items-center gap-2 text-body">
					{#if run.owner}
						<Avatar name={run.owner.name} src={run.owner.avatar_url} size="xs" decorative />
					{/if}
					<span class="min-w-0 truncate">{run.name}</span>
				</span>
				<Spark curve={c.curve} dot live={isLive(run)} class="mt-3 mr-1 min-h-12 flex-1">
					{#snippet end()}
						<!-- The reading names its metric: a bare 2.023 says nothing (audit b.1 9). -->
						<span class="block max-w-28 truncate text-micro text-muted-foreground">{c.metric}</span>
						<span class="block text-large font-medium tabular-nums"
							>{formatNumber(r.last ?? NaN)}</span
						>
						{#if r.delta != null && r.delta !== 0}
							<span
								class={[
									'block text-micro tabular-nums',
									good ? 'text-state-finished' : 'text-muted-foreground'
								]}
								>{r.delta < 0 ? '↓' : '↑'}
								{formatNumber(Number(Math.abs(r.delta).toPrecision(2)))}</span
							>
						{/if}
					{/snippet}
				</Spark>
			</a>
		{/each}
	</div>
</Tile>
