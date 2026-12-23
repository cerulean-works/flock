<script lang="ts">
	import { Button, Icon, hint } from '@cerulean-works/ui';
	import { byDifference, pairRows, sameValue, type PairRow } from '#lib/compare.ts';
	import { formatScore } from '#lib/evals.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { RunDetail } from '#lib/types.ts';
	import { dateTime, duration, formatNumber, formatValue, gpus, hours } from '#lib/utils.ts';

	/**
	 * Two runs' facts side by side (the compare page's Summary, Config and System): one flat table,
	 * what differs in full ink and what agrees muted, so the eye lands on the differences.
	 */
	interface Props {
		view: 'summary' | 'scores' | 'config' | 'system';
		a: RunDetail;
		b: RunDetail;
		/**
		 * Scores: each side's eval scores, `<task>/<metric>` and `suites/<suite>`, a training run's
		 * in-loop ones read as an eval run's (E23), so the two line up key by key.
		 */
		scores?: {
			a: Record<string, number>;
			b: Record<string, number>;
			/** Suites scored as accuracies: shown as percents, as the tasks' `acc_*` are. */
			percent?: string[];
		} | null;
		/** Keys narrowed to those containing it (the view bar's search). */
		query?: string;
	}

	let { view, a, b, scores = null, query = '' }: Props = $props();

	const matches = (key: string) => {
		const q = query.trim().toLowerCase();
		return !q || key.toLowerCase().includes(q);
	};

	// Summary: most different first until a header is clicked; wandb's bookkeeping left out.
	let order = $state<'difference' | 'key'>('difference');
	const summary = $derived.by(() => {
		const rows = pairRows(a.summary, b.summary, (k) => k.startsWith('_')).filter((r) =>
			matches(r.key)
		);
		return order === 'difference' ? byDifference(rows) : rows;
	});

	// Scores: what both runs scored, suites first, then tasks, each most different first; what
	// only one scored is counted at the foot. Accuracies read as percents, their gap in points.
	const scored = $derived.by(() => {
		const rows = pairRows(scores?.a ?? {}, scores?.b ?? {}).filter((r) => matches(r.key));
		const both = rows.filter((r) => r.a !== undefined && r.b !== undefined);
		const ordered = order === 'difference' ? byDifference(both) : both;
		const suite = (r: PairRow) => Number(!r.key.startsWith('suites/'));
		return {
			rows: ordered.toSorted((x, y) => suite(x) - suite(y)),
			onlyA: rows.filter((r) => r.b === undefined).map((r) => r.key),
			onlyB: rows.filter((r) => r.a === undefined).map((r) => r.key)
		};
	});
	const pairs = $derived(view === 'scores' ? scored.rows : summary);
	/** An accuracy (`acc_*` of a task) shows as a percent. */
	const percent = (key: string) =>
		view === 'scores' &&
		(/\/acc[^/]*$/.test(key) ||
			(key.startsWith('suites/') && !!scores?.percent?.includes(key.slice('suites/'.length))));

	// Config: the keys that differ, then the ones that agree, folded.
	const config = $derived(pairRows(a.config, b.config).filter((r) => matches(r.key)));
	const differs = $derived(config.filter((r) => !r.same));
	const agrees = $derived(config.filter((r) => r.same));
	let showSame = $state(false);

	// System: the run's own facts, in the run page's order.
	const facts = (r: RunDetail): [key: string, label: string, value: unknown][] => [
		['project', t('common.project'), `${r.entity}/${r.project}`],
		['state', t('compare.state'), t('compare.stateIs', { state: r.state })],
		['job_type', t('compare.jobType'), r.job_type],
		['created', t('common.created'), dateTime(r.created_at)],
		['runtime', t('compare.runtime'), r.runtime ? duration(r.runtime) : null],
		['gpus', t('compare.gpus'), gpus(r.gpu_type, r.gpu_count)],
		['gpu_hours', t('compare.gpuHours'), r.gpu_hours ? hours(r.gpu_hours) : null],
		['host', t('compare.host'), r.host],
		['program', t('compare.program'), r.program],
		['commit', t('compare.commit'), r.commit],
		['group', t('common.group'), r.group],
		['tags', t('common.tags'), r.tags.length ? r.tags.join(', ') : null],
		['owner', t('compare.owner'), r.owner_user?.name ?? null]
	];
	const system = $derived.by((): (PairRow & { label: string })[] => {
		const right = new Map(facts(b).map(([key, , value]) => [key, value]));
		return facts(a).map(([key, label, x]) => {
			const y = right.get(key);
			const same = sameValue(x ?? null, y ?? null);
			return { key, label, a: x, b: y, same, delta: null, spread: same ? 0 : 1 };
		});
	});

	const numeric = (r: PairRow) => typeof r.a === 'number' || typeof r.b === 'number';

	/** Full precision on hover, where the cell rounds or cuts. */
	const exact = (v: unknown) =>
		v === undefined ? t('compare.notLogged') : typeof v === 'number' ? String(v) : formatValue(v);
	const shown = (v: unknown, key = '') =>
		v === undefined
			? '—'
			: typeof v === 'number'
				? percent(key)
					? formatScore(v, 'acc')
					: formatNumber(v)
				: formatValue(v);
	const signed = (d: number, key = '') =>
		d === 0
			? '0'
			: `${d > 0 ? '+' : '−'}${percent(key) ? (100 * Math.abs(d)).toFixed(1) : formatNumber(Math.abs(d))}`;
</script>

<!-- A row with a number on either side sets both right, so a missing side's dash lines up. -->
{#snippet value(v: unknown, same: boolean, mono = false, right = typeof v === 'number', key = '')}
	<td
		class={[
			'truncate px-3 py-1.5',
			right && 'text-right tabular-nums',
			mono && 'font-mono text-small',
			same || v === undefined || v === null ? 'text-muted-foreground' : 'text-foreground'
		]}
		{@attach hint(exact(v))}
	>
		{shown(v, key)}
	</td>
{/snippet}

{#snippet head(columns: { label: string; right?: boolean }[])}
	<thead class="border-b border-divider text-small text-muted-foreground">
		<tr>
			{#each columns as c (c.label)}
				<th
					class={['px-3 py-2 font-medium whitespace-nowrap', c.right ? 'text-right' : 'text-left']}
					>{c.label}</th
				>
			{/each}
		</tr>
	</thead>
{/snippet}

{#snippet empty(text: string)}
	<p class="py-6 text-center text-body text-muted-foreground">{text}</p>
{/snippet}

<!-- The house table: flat, hairline rows of 36px, the text on the page's 20px edges. -->
<div class="bleed overflow-x-auto">
	{#if view === 'summary' || view === 'scores'}
		{#if pairs.length}
			<table
				class="w-full min-w-[40rem] table-fixed text-body [&_tr>*:first-child]:pl-5 [&_tr>*:last-child]:pr-5"
			>
				<colgroup>
					<col />
					<col class="w-[11rem]" />
					<col class="w-[11rem]" />
					<col class="w-[9rem]" />
				</colgroup>
				<thead class="border-b border-divider text-small text-muted-foreground">
					<tr>
						<th class="px-3 py-2 text-left font-medium">
							<button
								type="button"
								class="group/sort inline-flex items-center gap-1 hover:text-foreground"
								onclick={() => (order = 'key')}
								aria-pressed={order === 'key'}
							>
								{view === 'scores' ? t('evals.score') : t('compare.key')}
								<Icon
									name="arrow-up-down"
									size="xs"
									class={order === 'key'
										? 'text-foreground'
										: 'opacity-0 group-hover/sort:opacity-50'}
								/>
							</button>
						</th>
						<th class="px-3 py-2 text-right font-medium">A</th>
						<th class="px-3 py-2 text-right font-medium">B</th>
						<th class="px-3 py-2 text-right font-medium">
							<button
								type="button"
								class="group/sort inline-flex items-center gap-1 hover:text-foreground"
								onclick={() => (order = 'difference')}
								aria-pressed={order === 'difference'}
								{@attach hint(t('compare.mostDifferentFirst'))}
							>
								A − B
								<Icon
									name="arrow-down"
									size="xs"
									class={order === 'difference'
										? 'text-foreground'
										: 'opacity-0 group-hover/sort:opacity-50'}
								/>
							</button>
						</th>
					</tr>
				</thead>
				<tbody>
					{#each pairs as r (r.key)}
						<tr class="h-9 border-b border-divider">
							<td
								class={['truncate px-3 py-1.5', r.same && 'text-muted-foreground']}
								{@attach hint(r.key)}>{r.key}</td
							>
							{@render value(r.a, r.same, false, numeric(r), r.key)}
							{@render value(r.b, r.same, false, numeric(r), r.key)}
							<td
								class={[
									'px-3 py-1.5 text-right tabular-nums',
									r.delta ? 'text-foreground' : 'text-muted-foreground'
								]}
								{@attach hint(r.delta != null ? String(r.delta) : undefined)}
							>
								{r.delta != null ? signed(r.delta, r.key) : r.same ? '' : '—'}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
			{#if view === 'scores' && (scored.onlyA.length || scored.onlyB.length)}
				<!-- What only one run scored, named at the foot as the charts do. -->
				<p class="flex gap-4 px-5 py-2 text-small text-muted-foreground">
					{#each [['A', scored.onlyA], ['B', scored.onlyB]] as const as [label, keys] (label)}
						{#if keys.length}
							<span {@attach hint(keys.join('\n'))}>
								{t('compare.onlyScored', { side: label, metrics: keys })}
							</span>
						{/if}
					{/each}
				</p>
			{/if}
		{:else if view === 'scores'}
			{@render empty(query.trim() ? t('compare.noScoresMatch') : t('compare.noScoreInBoth'))}
		{:else}
			{@render empty(query.trim() ? t('compare.noSummaryMatch') : t('compare.noSummary'))}
		{/if}
	{:else if view === 'config'}
		{#if config.length}
			<table
				class="w-full min-w-[40rem] table-fixed text-body [&_tr>*:first-child]:pl-5 [&_tr>*:last-child]:pr-5"
			>
				<colgroup>
					<col class="w-[40%]" />
					<col />
					<col />
				</colgroup>
				{@render head([{ label: t('compare.key') }, { label: 'A' }, { label: 'B' }])}
				<tbody>
					{#each differs as r (r.key)}
						<tr class="h-9 border-b border-divider">
							<td class="truncate px-3 py-1.5" {@attach hint(r.key)}>{r.key}</td>
							{@render value(r.a, false, false, numeric(r))}
							{@render value(r.b, false, false, numeric(r))}
						</tr>
					{:else}
						<tr class="h-9 border-b border-divider">
							<td colspan="3" class="px-3 py-1.5 text-muted-foreground"
								>{t('compare.noDifferences')}</td
							>
						</tr>
					{/each}
					{#if agrees.length}
						<!-- The keys that agree, folded: one value each, across both columns. -->
						<tr class="h-9 border-b border-divider">
							<td colspan="3" class="px-3 py-1.5">
								<Button
									variant="quiet"
									size="sm"
									icon="chevron-right"
									class="-ml-2 text-body aria-expanded:[&_svg]:rotate-90"
									aria-expanded={showSame}
									onclick={() => (showSame = !showSame)}
								>
									{t('compare.theSame', { n: agrees.length })}
								</Button>
							</td>
						</tr>
						{#if showSame}
							{#each agrees as r (r.key)}
								<tr class="h-9 border-b border-divider text-muted-foreground">
									<td class="truncate px-3 py-1.5" {@attach hint(r.key)}>{r.key}</td>
									<td colspan="2" class="truncate px-3 py-1.5" {@attach hint(exact(r.a))}
										>{shown(r.a)}</td
									>
								</tr>
							{/each}
						{/if}
					{/if}
				</tbody>
			</table>
		{:else}
			{@render empty(query.trim() ? t('compare.noConfigMatch') : t('compare.noConfig'))}
		{/if}
	{:else}
		<table
			class="w-full min-w-[40rem] table-fixed text-body [&_tr>*:first-child]:pl-5 [&_tr>*:last-child]:pr-5"
		>
			<colgroup>
				<col class="w-[12rem]" />
				<col />
				<col />
			</colgroup>
			{@render head([{ label: '' }, { label: 'A' }, { label: 'B' }])}
			<tbody>
				{#each system as r (r.key)}
					<tr class="h-9 border-b border-divider">
						<td class="px-3 py-1.5 text-muted-foreground">{r.label}</td>
						{@render value(r.a ?? undefined, r.same, r.key === 'commit')}
						{@render value(r.b ?? undefined, r.same, r.key === 'commit')}
					</tr>
				{/each}
			</tbody>
		</table>
	{/if}
</div>
