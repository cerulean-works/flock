<script lang="ts">
	import { Button, Checkbox, Icon, Swatch, hint } from '@cerulean-works/ui';
	import { valueLabel } from '#lib/chart/grouping.ts';
	import { displayKey, metricLabel, type Proposal } from '#lib/groups.ts';
	import Message from '#lib/components/Message.svelte';
	import { t } from '#lib/i18n/index.ts';
	import { formatNumber } from '#lib/utils.ts';
	import { runHref } from '#lib/workspace/url.ts';
	import {
		axisSummary,
		cellTint,
		layoutGrid,
		orderedAxes,
		repeatText,
		strongTint
	} from './propose.ts';

	/**
	 * One proposed group, as the assistant's message shows it: its name and why, its axes and
	 * their values, how its runs cover those axes (a strip for one, a heatmap for two, each cell
	 * tinted by its best value), its best run and its repeats. The latest proposals can be
	 * renamed, left out of the create or removed; earlier ones are read only.
	 */

	interface Props {
		entity: string;
		project: string;
		proposal: Proposal;
		/** The hue the group will be saved with. */
		color: string;
		/** The latest set's cards can be changed; earlier ones are history. */
		live: boolean;
		included?: boolean;
		name?: string;
		onremove?: () => void;
		/** While and after creating it. */
		status?: 'creating' | 'done' | 'failed' | null;
		failure?: string | null;
	}

	let {
		entity,
		project,
		proposal: p,
		color,
		live,
		included = $bindable(true),
		name = $bindable(p.name),
		onremove,
		status = null,
		failure = null
	}: Props = $props();

	const layout = $derived(p.grid ? layoutGrid(p.grid, p.best_order, p.best?.run ?? null) : null);
	const two = $derived(!!layout && layout.ys[0] !== null);
	const repeats = $derived(repeatText(p));
	/** Axes beyond this many wait behind "+N more keys vary". */
	const MAX_AXES = 4;
	const axes = $derived(orderedAxes(p));
	let allAxes = $state(false);
	const off = $derived(live && !included);

	const cellTitle = (x: unknown, y: unknown, runs: number, best: number | null) =>
		[
			`${displayKey(p.grid!.x)} = ${valueLabel(x)}`,
			two ? `${displayKey(p.grid!.y!)} = ${valueLabel(y)}` : null,
			t('groups.runs', { n: runs }),
			best !== null && p.best_key
				? t('groups.cellBest', { metric: metricLabel(p.best_key), value: formatNumber(best) })
				: null
		]
			.filter(Boolean)
			.join(' · ');
</script>

<article
	class={[
		'relative overflow-hidden rounded-xl border bg-card transition-[opacity,border-color]',
		off ? 'border-dashed border-divider opacity-55' : 'border-divider',
		status === 'failed' && 'border-destructive/50'
	]}
	style:--hue={color}
	aria-label={name}
>
	<div class="grid gap-3 p-3.5">
		<header class="flex items-start gap-2.5">
			<Swatch {color} size="md" class="mt-[5px] flex-none" />
			<div class="min-w-0 flex-1">
				{#if live && status !== 'done'}
					<label>
						<span class="sr-only">{t('groups.groupName')}</span>
						<input
							bind:value={name}
							class="-mx-1 w-full min-w-0 truncate rounded-xs px-1 text-large leading-6 font-medium hover:bg-muted/60 focus-visible:bg-muted/60"
							maxlength={128}
							disabled={status === 'creating'}
						/>
					</label>
				{:else}
					<h3 class="truncate text-large leading-6 font-medium">{name}</h3>
				{/if}
				<p class="mt-0.5 text-body text-pretty text-muted-foreground">{p.why}</p>
			</div>
			<span
				class="mt-0.5 flex-none rounded-full bg-muted px-2 py-0.5 text-small text-muted-foreground tabular-nums"
			>
				{t('groups.runs', { n: p.runs.length })}
			</span>
			{#if status === 'creating'}
				<Icon name="loader-circle" class="mt-1 flex-none animate-spin text-muted-foreground" />
			{:else if status === 'done'}
				<span class="mt-0.5 flex items-center gap-1 text-small text-state-finished">
					<Icon name="check" size="sm" />{t('groups.proposalCreated')}
				</span>
			{:else if live}
				<label
					class="mt-0.5 flex flex-none cursor-pointer items-center gap-1.5 rounded-md px-1 text-small text-muted-foreground select-none hover:text-foreground"
					{@attach hint(included ? t('groups.leaveGroupOut') : t('groups.createThisGroup'))}
				>
					<Checkbox bind:checked={included} aria-label={t('groups.createNamed', { name })} />
					{t('common.create')}
				</label>
				{#if onremove}
					<Button
						variant="quiet"
						size="icon-sm"
						icon="x"
						class="-mt-0.5 -mr-1 flex-none"
						aria-label={t('groups.dontGroup', { name })}
						{@attach hint(t('groups.dontGroupRuns'))}
						onclick={onremove}
					/>
				{/if}
			{/if}
		</header>

		{#if axes.length}
			<dl class="grid gap-1.5">
				{#each axes.slice(0, allAxes ? axes.length : MAX_AXES) as axis (axis)}
					{@const s = axisSummary(p.values[axis] ?? [])}
					<div class="flex min-w-0 items-center gap-2">
						<dt
							class="w-28 flex-none truncate font-mono text-small text-muted-foreground"
							{@attach hint(displayKey(axis))}
						>
							{displayKey(axis)}
						</dt>
						<dd class="flex min-w-0 flex-wrap items-center gap-1">
							{#if s.kind === 'chips'}
								{#each s.values as v, i (i)}
									<span
										class="rounded-md bg-[color-mix(in_oklab,var(--hue)_12%,transparent)] px-1.5 py-px font-mono text-small"
									>
										{valueLabel(v)}
									</span>
								{/each}
							{:else}
								<!-- Many numbers (a random search): their range, and where each falls. -->
								<span class="font-mono text-small tabular-nums">{formatNumber(s.lo)}</span>
								<span
									class="relative mx-1 h-3.5 w-36 rounded-full bg-[color-mix(in_oklab,var(--hue)_8%,transparent)]"
									{@attach hint(t('groups.valuesHint', { n: s.n, log: s.log }))}
									aria-hidden="true"
								>
									{#each s.at as at, i (i)}
										<span
											class="absolute top-1/2 size-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full opacity-70"
											style:left="{4 + at * 92}%"
											style:background={color}
										></span>
									{/each}
								</span>
								<span class="font-mono text-small tabular-nums">{formatNumber(s.hi)}</span>
								<span class="ml-1 text-small text-faint">
									{t('groups.values', { n: s.n, log: s.log })}
								</span>
							{/if}
						</dd>
					</div>
				{/each}
			</dl>
			{#if axes.length > MAX_AXES}
				<Button
					variant="link"
					class="-mt-1.5 justify-self-start text-small font-normal text-muted-foreground hover:text-foreground hover:no-underline"
					onclick={() => (allAxes = !allAxes)}
				>
					{allAxes
						? t('groups.showFewer')
						: t('groups.moreKeysVary', { n: axes.length - MAX_AXES })}
				</Button>
			{/if}
		{/if}

		{#if layout && p.grid}
			<!-- Coverage: which values (pairs) have runs, tinted by how good each one's best is. -->
			<figure class="grid gap-1.5">
				<div class="overflow-x-auto pb-0.5">
					<table class="border-separate border-spacing-[3px] text-micro tabular-nums">
						{#if two}
							<thead>
								<tr>
									<th></th>
									<th
										colspan={layout.xs.length}
										class="pb-0.5 text-left font-mono font-normal text-faint"
									>
										{displayKey(p.grid.x)} →
									</th>
								</tr>
								<tr>
									<th class="pr-1.5 text-right font-mono font-normal text-faint">
										{displayKey(p.grid.y!)} ↓
									</th>
									{#each layout.xs as x, i (i)}
										<th
											class="max-w-20 min-w-11 truncate px-1 text-center font-mono font-normal text-muted-foreground"
										>
											{valueLabel(x)}
										</th>
									{/each}
								</tr>
							</thead>
						{/if}
						<tbody>
							{#each layout.rows as row, r (r)}
								<tr>
									{#if two}
										<th
											class="max-w-28 truncate pr-1.5 text-right font-mono font-normal text-muted-foreground"
										>
											{valueLabel(layout.ys[r])}
										</th>
									{/if}
									{#each row as cell, c (c)}
										{#if cell}
											<td
												class={[
													'h-9 min-w-11 rounded-md px-1.5 text-center align-middle',
													cell.isBest && 'outline-2 -outline-offset-1',
													strongTint(cell.strength) && 'font-medium'
												]}
												style:background={off ? 'var(--muted)' : cellTint(color, cell.strength)}
												style:outline-color={cell.isBest ? color : undefined}
												{@attach hint(cellTitle(cell.x, cell.y, cell.runs, cell.best))}
											>
												{#if two}
													{cell.runs}
												{:else}
													<div class="max-w-24 truncate font-mono text-micro">
														{valueLabel(cell.x)}
													</div>
													<div class="text-micro text-muted-foreground">
														{t('groups.runs', { n: cell.runs })}
													</div>
												{/if}
											</td>
										{:else}
											<td
												class="h-9 min-w-11 rounded-md border border-dashed border-divider text-center text-faint"
												{@attach hint(t('groups.noRunsHere'))}
											>
												{#if !two}
													<div class="font-mono">{valueLabel(layout.xs[c])}</div>
												{/if}
												–
											</td>
										{/if}
									{/each}
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
				<figcaption
					class="flex flex-wrap items-center gap-x-3 gap-y-1 text-small text-muted-foreground"
				>
					{#if two}
						<span>{t('groups.cellsAbout')}</span>
					{/if}
					{#if layout.possible > layout.covered}
						<span>
							{t('groups.combinationsRun', {
								covered: layout.covered,
								possible: layout.possible
							})}
						</span>
					{/if}
					{#if p.best_key && p.best_order}
						<span class="flex items-center gap-1.5">
							<span>{t('groups.metricWorse', { metric: metricLabel(p.best_key) })}</span>
							<span
								class="h-1.5 w-10 rounded-full"
								style:background="linear-gradient(to right, {cellTint(color, 0)}, {cellTint(
									color,
									1
								)})"
								aria-hidden="true"
							></span>
							<span>{t('groups.better')}</span>
						</span>
					{/if}
				</figcaption>
			</figure>
		{/if}

		{#if p.best || repeats}
			<div
				class="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-divider pt-2.5 text-body"
			>
				{#if p.best}
					<span class="flex min-w-0 items-center gap-1.5">
						<Icon name="trophy" size="sm" class="flex-none" style="color: {color}" />
						<span class="text-muted-foreground">{t('groups.best')}</span>
						<a
							class="truncate font-medium hover:underline"
							href={runHref(entity, project, p.best.run)}
							target="_blank"
							rel="noopener"
						>
							{p.best.name}
						</a>
						{#if p.best_key}
							<span class="text-muted-foreground">
								{metricLabel(p.best_key)}
								<span class="font-medium text-foreground tabular-nums">
									{formatNumber(p.best.value)}
								</span>
							</span>
							{#if p.best.mean != null && (p.best.n ?? 0) > 1}
								<span class="text-muted-foreground" {@attach hint(t('groups.rankedByMean'))}>
									<Message
										text={t('groups.meanOf', {
											n: p.best.n!,
											mean: formatNumber(p.best.mean),
											std: p.best.std != null ? formatNumber(p.best.std) : null
										})}
									>
										{#snippet value(inner)}<span class="text-foreground tabular-nums">{inner}</span
											>{/snippet}
									</Message>
								</span>
							{/if}
						{/if}
					</span>
				{/if}
				{#if repeats}
					<span class="text-muted-foreground">{t('groups.repeatsAveraged', { repeats })}</span>
				{/if}
			</div>
		{/if}

		{#if status === 'failed' && failure}
			<p class="text-body text-destructive" role="alert">
				{t('groups.notCreated', { why: failure })}
			</p>
		{/if}
	</div>
</article>
