<script lang="ts" module>
	/** Home's arrival plays once per load of the app (H13), not on every way back to it. */
	let arrived = false;
</script>

<script lang="ts">
	import {
		Button,
		CommandPalette,
		EmptyState,
		PaletteController,
		getKeymap,
		hint
	} from '@cerulean-works/ui';
	import { onMount } from 'svelte';
	import BudgetTile from '#lib/components/home/BudgetTile.svelte';
	import CreditsTile from '#lib/components/home/CreditsTile.svelte';
	import ClusterTile from '#lib/components/home/ClusterTile.svelte';
	import PlotTile from '#lib/components/home/PlotTile.svelte';
	import RunRows from '#lib/components/home/RunRows.svelte';
	import Tile from '#lib/components/home/Tile.svelte';
	import { pollFeed } from '#lib/data/feed.svelte.ts';
	import { pins } from '#lib/home/pins.svelte.ts';
	import { greeting } from '#lib/home/greeting.ts';
	import { homeStatus } from '#lib/home/status.ts';
	import { homeField } from '#lib/palette/context.svelte.ts';
	import { runsSource } from '#lib/palette/runs.svelte.ts';
	import { shellSources } from '#lib/palette/shell.svelte.ts';
	import { liveFirst, type HomeRun } from '#lib/home/runs.ts';
	import { LIVE_STATES } from '#lib/types.ts';
	import LiveChart from '#lib/components/home/LiveChart.svelte';
	import { runHref } from '#lib/workspace/url.ts';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	// The first time in, the field rises and the tiles follow; after that Home just shows. The
	// server always draws the arrival's first frame: its module outlives one visitor, and HTML
	// drawn without it would show the tiles once before they rise.
	const arrive = import.meta.env.SSR || !arrived;
	// eslint-disable-next-line no-useless-assignment -- module state, read by the next Home
	if (!import.meta.env.SSR) arrived = true;
	/** The tiles' places in the arrival, in the order they are drawn. */
	let order = 0;
	const next = () => ++order;

	$effect(() => pollFeed());

	// Home's own command field: the palette inline, with the app's rows and the runs shown here.
	const keymap = getKeymap();
	let fieldBox = $state<HTMLElement | null>(null);
	const field = () => fieldBox?.querySelector('input') ?? null;
	const palette = new PaletteController({
		variant: 'inline',
		navigate: (href) => keymap.navigate(href),
		// Escape with nothing left to undo lets go of the field.
		onclose: () => field()?.blur()
	});
	$effect(() => shellSources(palette, keymap));
	const showing = $derived(palette.visible);
	// The cursor starts in the field, quietly (focusing it peeks at Recent: folded again at
	// once), and Cmd+K comes back to it, with the peek, rather than opening the dialog.
	onMount(() => {
		field()?.focus();
		palette.fold();
		homeField.focus = () => {
			field()?.focus();
			palette.peek();
		};
		return () => {
			homeField.focus = null;
		};
	});

	const now = $derived(data.org ? data.now : 0);

	/** Runs the tile lists; it scrolls past what fits its 2x2 cells. */
	const ROWS = 30;
	// One list, the viewer's first (Harry: "merged, but bias my runs first"): their live runs, the
	// team's live runs (so it's less like fighting alone), then the viewer's that just ended.
	const isLive = (r: HomeRun) => LIVE_STATES.has(r.state);
	const mineAll = $derived(data.org ? liveFirst(data.mine) : []);
	const teamAll = $derived(data.org ? liveFirst(data.team) : []);
	const runs = $derived(
		[
			...mineAll.filter(isLive),
			...teamAll.filter(isLive),
			...mineAll.filter((r) => !isLive(r)),
			...teamAll.filter((r) => !isLive(r))
		].slice(0, ROWS)
	);
	const me = $derived(data.shell.me?.id ?? null);
	// The Runs list and the live runs, in step: a hovered row's run comes into the pair; the
	// pair's rows are lit.
	let rowHovered = $state<string | null>(null);
	let liveShown = $state<string[]>([]);

	// The welcome (Harry: "invite people back"): one line from the viewer's clock, their live
	// runs and when they were last here. Written once mounted, as the server's clock isn't theirs.
	let welcome = $state<string | null>(null);
	onMount(() => {
		const now = new Date();
		const today = now.toDateString();
		const store = (key: string, value?: string) => {
			try {
				if (value === undefined) return localStorage.getItem(key);
				localStorage.setItem(key, value);
			} catch {
				// Storage off: every visit reads as the first, which only costs the gap lines.
			}
			return null;
		};
		const last = Number(store('flock:home:last-visit')) || null;
		const g = greeting({
			now,
			name: data.shell.me?.name?.split(' ')[0] ?? null,
			live: mineAll.filter(isLive).map((r) => ({ name: r.name, runtime: r.runtime })),
			landed: last
				? mineAll.filter((r) => r.kind === 'run_finished' && r.at * 1000 > last).length
				: 0,
			lastVisit: last,
			eggToday: store('flock:home:egg-day') === today,
			roll: Math.random()
		});
		welcome = g.text;
		store('flock:home:last-visit', String(now.getTime()));
		if (g.egg) store('flock:home:egg-day', today);
	});
	// The field (and Cmd+K) finds the runs shown here by name.
	$effect(() =>
		palette.source(
			runsSource(
				[...mineAll, ...teamAll].map((r) => ({
					label: r.name,
					href: runHref(r.org, r.project, r.id),
					project: r.project
				}))
			)
		)
	);

	// Pins live in this browser: the server can't draw them, so they join once mounted.
	let mounted = $state(false);
	onMount(() => (mounted = true));
	const pinned = $derived(data.org && mounted ? pins.of(data.org) : []);

	// ---- The status tab (H3): since the viewer last looked, kept in this browser -------------
	const SEEN = 'flock:home-seen';
	const DISMISSED = 'flock:home-dismissed';
	let since = $state<number | null>(null);
	let dismissed = $state<Set<string>>(new Set());
	onMount(() => {
		try {
			since = Number(localStorage.getItem(SEEN)) || now - 86_400;
			dismissed = new Set(JSON.parse(localStorage.getItem(DISMISSED) ?? '[]'));
		} catch {
			since = now - 86_400;
		}
		const seen = () => {
			try {
				localStorage.setItem(SEEN, String(Date.now() / 1000));
			} catch {
				// Private windows: every visit is the first.
			}
		};
		addEventListener('pagehide', seen);
		return () => {
			removeEventListener('pagehide', seen);
			seen();
		};
	});
	const status = $derived(
		data.org && since != null ? homeStatus(data.mine, data.budget, since, now, dismissed) : null
	);
	function dismiss(id: string) {
		dismissed = new Set([...dismissed, id]);
		try {
			localStorage.setItem(DISMISSED, JSON.stringify([...dismissed].slice(-50)));
		} catch {
			// Kept for the visit.
		}
	}
	const TONE = {
		failed: 'bg-state-failed',
		warn: 'bg-state-preempting',
		done: 'bg-state-finished'
	} as const;
</script>

<svelte:head>
	<title>Flock</title>
</svelte:head>

{#snippet above()}
	{#if status}
		{@const s = status}
		<!-- A band the field's width, tucked 8px behind its top edge so the field's corners sit
		     over it (Harry: not a tab off to one side): one fact, one action. -->
		<!-- It slides up from behind the field a beat after Home shows. -->
		<div
			class="absolute inset-x-0 bottom-[calc(100%-8px)] z-0 flex min-w-0 animate-arrive items-center gap-2 rounded-t-lg bg-muted pt-1.5 pr-3 pb-3.5 pl-3.5 text-small text-muted-foreground"
			style:--arrive-from="100%"
			style:--arrive-duration="260ms"
			style:--arrive-delay={arrive ? '560ms' : '350ms'}
		>
			<span class="size-1.5 flex-none rounded-full {TONE[s.tone]}"></span>
			<span class="min-w-0 truncate text-foreground/80">{s.text}</span>
			<span aria-hidden="true">·</span>
			<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- built with resolve() -->
			<a href={s.action.href} class="flex-none font-medium text-foreground hover:underline"
				>{s.action.label}</a
			>
			<Button
				variant="quiet"
				size="icon-xs"
				icon="x"
				class="ml-auto size-5 flex-none hover:bg-background/60"
				aria-label="Dismiss"
				{@attach hint('Dismiss')}
				onclick={() => dismiss(s.id)}
			/>
		</div>
	{/if}
{/snippet}

{#if !data.org}
	<main class="min-h-0 flex-1 overflow-y-auto">
		<EmptyState
			class="pt-[12vh]"
			title="No organization yet"
			description="Ask an admin to invite you."
		/>
	</main>
{:else}
	<div class="flex min-h-0 flex-1 flex-col">
		<main class="min-h-0 flex-1 overflow-y-auto px-4 md:px-6" data-arriving={arrive || undefined}>
			<!-- One block (Harry): the welcome, the field and the tiles, centred in the window a touch
			     above the middle; taller than the window, it starts at the top and scrolls. -->
			<div class="flex min-h-full flex-col justify-center pt-10 pb-[max(2.5rem,6vh)]">
				<!-- The arrival (H13): the field rises into place first; once it has landed (60ms + 420ms)
				     the greeting and the tiles follow together, the tiles a beat apart (Harry). -->
				<div class="relative z-20 mx-auto w-full max-w-240">
					<!-- While the status band shows, the greeting rises to make room; the field stays put. -->
					<div
						class={[
							'mb-6 min-h-9 text-center transition-transform duration-300',
							'ease-[cubic-bezier(0,0,0.2,1)]',
							status && '-translate-y-6'
						]}
					>
						{#if welcome}
							<h1
								class="animate-arrive text-display font-medium"
								style:--arrive-duration="500ms"
								style:--arrive-delay={arrive ? '480ms' : '0ms'}
							>
								{welcome}
							</h1>
						{/if}
					</div>
					<div
						bind:this={fieldBox}
						class="[[data-arriving]_&]:animate-arrive"
						style:--arrive-delay="60ms"
					>
						<CommandPalette controller={palette} {above} />
					</div>
				</div>
				<div
					class={[
						'mx-auto mt-10 grid w-full max-w-240 grid-flow-dense grid-cols-2 gap-3 transition-opacity',
						'duration-200 md:auto-rows-[10.5rem] md:grid-cols-4',
						showing && 'pointer-events-none opacity-25'
					]}
					style:--arrive-delay={arrive ? '480ms' : undefined}
					aria-hidden={showing}
				>
					{#if runs.length}
						<Tile kind="runs" title="Runs" bare scroll index={next()}>
							<RunRows
								{runs}
								{now}
								{me}
								who
								lit={liveShown}
								onhover={(key) => (rowHovered = key)}
							/>
						</Tile>
					{/if}
					<!-- Right of the runs (2x2): Budget and Cluster a cell each, then the first pin (or the
				     live runs) as a 2x1 strip; more pins follow as strips. -->
					{#if data.credits}
						{@const i = next()}
						{#await data.credits}
							<CreditsTile credits={null} index={i} />
						{:then credits}
							<CreditsTile {credits} down={!credits} index={i} />
						{/await}
					{:else if data.budget}
						<BudgetTile budget={data.budget} index={next()} />
					{/if}
					<!-- Always its cell: faded when no Canopy is connected, so the grid keeps its shape. -->
					<ClusterTile cluster={data.cluster} down={data.clusterDown} index={next()} />
					{#each pinned.slice(0, 1) as pin (`${pin.project}/${pin.run}/${pin.metric}`)}
						<PlotTile {pin} index={next()} draw={arrive} />
					{:else}
						{#if runs.length}
							<LiveChart
								{runs}
								{me}
								hovered={rowHovered}
								onshow={(keys) => (liveShown = keys)}
								index={next()}
							/>
						{/if}
					{/each}
					{#each pinned.slice(1) as pin (`${pin.project}/${pin.run}/${pin.metric}`)}
						<PlotTile {pin} index={next()} draw={arrive} />
					{/each}
				</div>
			</div>
		</main>
	</div>
{/if}
