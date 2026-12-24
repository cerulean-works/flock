<script lang="ts" module>
	import { Button, Icon, heatFill, hint } from '@cerulean-works/ui';
	import type { Scale } from '#lib/eval-table.ts';
	import { t, type MessageKey } from '#lib/i18n/index.ts';

	/** A row as the table draws it: its cells by column, and its mean rank. */
	export interface SuiteRow {
		/** Unique among the rows. */
		key: string;
		cells: Record<
			string,
			{ value: number | null; rank: number | null; heat: number | null; otherHash: string | null }
		>;
		meanRank: number | null;
		/** Drawn under the row before it, muted (a model's older runs). */
		sub?: boolean;
	}

	const SCALES = {
		accuracy: 'evals.accuracy',
		bpb: 'evals.bitsPerByte',
		loss_per_token: 'evals.lossPerToken',
		perplexity: 'evals.perplexity'
	} as const satisfies Record<Scale, MessageKey>;
	/** A scale in words. A task's metric named as a column by hand may be on none of them (`f1`,
	 * `pass_rate`): it reads as its own name. */
	export const scaleText = (s: string | null) => {
		if (s === null) return t('evals.scaleUnknown');
		return s in SCALES ? t(SCALES[s as Scale]) : s;
	};
</script>

<!--
	@component
	Suites as columns and runs (or models) as rows, each cell tinted by where it sits between its
	column's worst and best, with its rank beside it: the project's Evals preset (EvalsTable) and
	the org's leaderboard both draw through it. The row's first cell is the caller's (`name`).
-->
<script lang="ts" generics="R extends SuiteRow">
	import { tick, type Snippet } from 'svelte';
	import { parentsOf, suiteLabel, type SuiteColumns, type SuiteSort } from '#lib/eval-table.ts';
	import { formatScore } from '#lib/evals.ts';
	import ColumnResizer from './ColumnResizer.svelte';

	interface Props {
		table: SuiteColumns;
		/** The columns shown, in order, each with its depth below a top column. */
		shown: readonly { suite: string; depth: number }[];
		rows: readonly R[];
		/** Columns opened to show their member suites. */
		open: Set<string>;
		sort: SuiteSort;
		onsort: (key: string) => void;
		/** The first column's header: `Run`, `Model`. */
		nameHeader: string;
		/** The mean rank's caption and hint. */
		meanCaption: string;
		meanHelp: string;
		/** A row's first cell: its name, and whatever goes beside it. */
		name: Snippet<[R]>;
		/** Right-click on a row. */
		onrowmenu?: (row: R, e: MouseEvent) => void;
		/** Shown in place of the table when there are no rows. */
		empty?: Snippet;
	}

	let {
		table,
		shown,
		rows,
		open,
		sort,
		onsort,
		nameHeader,
		meanCaption,
		meanHelp,
		name,
		onrowmenu,
		empty
	}: Props = $props();

	// Every column starts wide enough for its name (up to 240px), so a name isn't cut while the
	// page has room; a longer one shows whole on hover. Each edge drags.
	let widths = $state.raw<Readonly<Record<string, number>>>({});
	const widthOf = (suite: string) =>
		widths[suite] ??
		Math.max(
			128,
			Math.min(240, suiteLabel(suite, table.columns[suite]?.scale ?? null).name.length * 7 + 56)
		);

	let scroller = $state<HTMLDivElement>();
	/** Open the columns above `suite`, then scroll its column to just past the names. */
	export async function scrollToColumn(suite: string) {
		for (const parent of parentsOf(table, suite)) open.add(parent);
		await tick();
		const cell = scroller?.querySelector<HTMLElement>(`th[data-suite="${CSS.escape(suite)}"]`);
		const names = scroller?.querySelector<HTMLElement>('th[data-names]');
		if (cell && names) scroller!.scrollTo({ left: cell.offsetLeft - names.offsetWidth });
	}

	// Neighbouring columns of one group (`base easy`, `paloma`) share a band above their headers.
	// A lone column named as its group needs no band label.
	const bands = $derived.by(() => {
		const out: { key: string; group: string; span: number; named: boolean }[] = [];
		for (const { suite } of shown) {
			const { group, name } = suiteLabel(suite, table.columns[suite]?.scale ?? null);
			const last = out.at(-1);
			if (last?.group === group) last.span++;
			else out.push({ key: suite, group, span: 1, named: name !== group });
		}
		return out;
	});
	const banded = $derived(bands.some((b) => b.span > 1 || b.named));

	/** The way a column sorts the table, or null when another does. */
	const sorted = (key: string) => (sort?.key === key ? (sort.best ? 'desc' : 'asc') : null);
	const meanRank = (rank: number | null) => (rank === null ? '–' : rank.toFixed(1));
</script>

<!-- The sort's arrow, the icon every table's header uses. -->
{#snippet arrowOf(key: string)}
	{#if sorted(key) === 'desc'}<Icon
			name="arrow-down"
			size="xs"
		/>{:else if sorted(key) === 'asc'}<Icon name="arrow-up" size="xs" />{/if}
{/snippet}

<!-- A number column's header: its name on one line, its scale or count on the next, both centered
     over the numbers, with slots either side as wide as a cell's rank, the right one holding the
     sort arrow. `opener` is an opening column's arrow, at the start of the second line. -->
{#snippet header(key: string, label: string, caption: string, help: string, opener?: Snippet)}
	<button
		type="button"
		class="flex w-full items-center justify-center font-medium hover:text-foreground"
		onclick={() => onsort(key)}
		{@attach hint(help)}
	>
		<span class="w-4 flex-none"></span>
		<span class="min-w-0 truncate">{label}</span>
		<span class="grid w-4 flex-none place-items-center pl-1 text-foreground"
			>{@render arrowOf(key)}</span
		>
	</button>
	<div class="relative flex h-5 items-center justify-center text-micro text-faint">
		{@render opener?.()}
		<span class="min-w-0 truncate px-4">{caption}</span>
	</div>
{/snippet}

<div class="absolute inset-0 overflow-auto pb-18" bind:this={scroller}>
	{#if !rows.length}
		{@render empty?.()}
	{:else}
		<table class="border-collapse text-body tabular-nums">
			<thead class="sticky top-0 z-2 bg-background">
				{#if banded}
					<tr class="text-small text-muted-foreground">
						<th class="sticky left-0 z-1 bg-background"></th>
						<th class="sticky left-72 z-1 bg-background max-sm:static"></th>
						{#each bands as band (band.key)}
							<th
								colspan={band.span}
								class="h-6.5 border-l border-divider px-3 pt-1.5 text-left font-normal whitespace-nowrap"
							>
								{#if band.span > 1 || band.named}
									{band.group}
									{#if band.span > 1}<span class="ml-0.5 text-faint">{band.span}</span>{/if}
								{/if}
							</th>
						{/each}
					</tr>
				{/if}
				<tr class="border-b text-small text-muted-foreground">
					<th
						class="sticky left-0 z-1 w-72 min-w-72 bg-background px-4 pb-6.5 text-left align-bottom font-medium max-sm:w-44 max-sm:min-w-44"
						data-names
					>
						<button
							type="button"
							class="font-medium hover:text-foreground"
							onclick={() => onsort('name')}
						>
							<span class="inline-flex items-center gap-1"
								>{nameHeader} <span class="text-foreground">{@render arrowOf('name')}</span></span
							>
						</button>
					</th>
					<!-- The mean rank stays beside the names as the columns scroll (E30). -->
					<th
						class="sticky left-72 z-1 w-32 border-r border-divider bg-background px-3 py-1.5 align-bottom font-normal max-sm:left-44 max-sm:w-24"
					>
						{@render header('mean', t('evals.meanRank'), meanCaption, meanHelp)}
					</th>
					{#each shown as { suite, depth } (suite)}
						{@const column = table.columns[suite]}
						{@const width = widthOf(suite)}
						<th
							class={['group/h relative px-3 py-1.5 align-bottom font-normal', depth && 'bg-card']}
							style:width="{width}px"
							style:min-width="{width}px"
							style:max-width="{width}px"
							data-suite={suite}
						>
							{#snippet opener()}
								{@const toggle = open.has(suite)
									? t('evals.closeSuites', { suite })
									: t('evals.openSuites', { suite })}
								<Button
									variant="quiet"
									size="icon-xs"
									icon="chevron-right"
									class="absolute top-0 -left-1 size-5 aria-expanded:[&_svg]:rotate-90"
									aria-expanded={open.has(suite)}
									aria-label={toggle}
									{@attach hint(toggle)}
									onclick={() => (open.has(suite) ? open.delete(suite) : open.add(suite))}
								/>
							{/snippet}
							{@render header(
								`suite/${suite}`,
								suiteLabel(suite, column?.scale ?? null).name,
								scaleText(column?.scale ?? null),
								`${suite}: ${scaleText(column?.scale ?? null)}`,
								column?.children.length ? opener : undefined
							)}
							<ColumnResizer {width} onresize={(w) => (widths = { ...widths, [suite]: w })} />
						</th>
					{/each}
				</tr>
			</thead>
			<tbody>
				{#each rows as row (row.key)}
					<tr
						class={[
							'group/row h-9 border-b border-divider hover:bg-muted',
							row.sub && 'text-muted-foreground'
						]}
						oncontextmenu={onrowmenu ? (e) => onrowmenu(row, e) : undefined}
					>
						<th
							scope="row"
							class="sticky left-0 z-1 w-72 max-w-72 bg-background px-4 text-left font-normal max-sm:w-44 max-sm:max-w-44"
						>
							{@render name(row)}
						</th>
						<td
							class="sticky left-72 z-1 border-r border-divider bg-background px-3 text-center whitespace-nowrap max-sm:left-44"
						>
							{row.sub ? '' : meanRank(row.meanRank)}
						</td>
						{#each shown as { suite, depth } (suite)}
							{@const cell = row.cells[suite]}
							{@const columnScale = table.columns[suite]?.scale ?? null}
							<td
								class={[
									'px-3 text-center whitespace-nowrap',
									depth && (cell?.heat ?? null) === null && 'bg-card'
								]}
								style:background-color={row.sub ? undefined : heatFill(cell?.heat ?? null)}
							>
								{#if !cell || cell.value === null}
									<span class="text-faint">–</span>
								{:else if cell.otherHash !== null}
									<span
										class="text-faint"
										{@attach hint(t('evals.otherHash', { hash: cell.otherHash.slice(0, 12) }))}
										>–</span
									>
								{:else}
									<!-- As wide as the rank after it, so the score sits in the middle. -->
									<span class="inline-block w-4"></span>
									<span {@attach hint(String(cell.value))}
										>{formatScore(
											cell.value,
											// An unknown scale reads as a plain number, never a percent.
											columnScale === 'accuracy' ? 'acc' : (columnScale ?? 'score')
										)}</span
									>
									<span class="inline-block w-4 text-left text-micro text-faint"
										>{cell.rank ?? ''}</span
									>
								{/if}
							</td>
						{/each}
					</tr>
				{/each}
			</tbody>
		</table>
	{/if}
</div>
