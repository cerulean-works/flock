<script lang="ts">
	import { CopyButton, EmptyState, Icon, hint } from '@cerulean-works/ui';
	import DataTable, { type Column } from '#lib/components/DataTable.svelte';
	import CommentAnchor from '#lib/components/comments/CommentAnchor.svelte';
	import EvalItems from '#lib/components/run/EvalItems.svelte';
	import { ITEMS_SCHEMA, RESULT_SCHEMAS, formatScore, itemTasks, runKeeps } from '#lib/evals.ts';
	import { t } from '#lib/i18n/index.ts';
	import { versionHref } from '#lib/models.ts';
	import type { EvalResults, ItemsView, RunDetail, RunModels } from '#lib/types.ts';
	import { dateTime, formatValue, relativeTime } from '#lib/utils.ts';

	/**
	 * An eval run's results file (025 D184): suites, tasks and what produced them. `models` names
	 * the version it scored, when Flock linked one (D182).
	 */
	let {
		run,
		results,
		models = null,
		view,
		onview
	}: {
		run: RunDetail;
		results: EvalResults;
		models?: RunModels | null;
		/** Where a link left the items list, and where to tell it moved (028). */
		view?: ItemsView;
		onview?: (view: ItemsView) => void;
	} = $props();

	const p = $derived(results.provenance);
	// When it was scored: relative, the date and time in the hint.
	const scoredAt = $derived(Date.parse(p.created_at) / 1000);

	// What produced the scores, in the order a reader checks two runs against each other.
	const provenance = $derived<[string, string | number | boolean | null | undefined][]>([
		[t('evals.model'), p.model],
		[t('evals.modelDigest'), p.model_digest],
		[t('evals.dtype'), p.dtype],
		[t('evals.batchTokens'), p.batch_tokens],
		[t('evals.maxLength'), p.max_length],
		[t('evals.addsBos'), p.add_bos],
		[t('evals.attention'), p.attention],
		[t('evals.sdpaKernel'), p.sdpa_backend],
		[t('evals.device'), p.device],
		[t('evals.flockCommit'), p.flock_commit],
		[
			t('evals.libraries'),
			`torch ${p.torch}, transformers ${p.transformers}, tokenizers ${p.tokenizers}, datasets ${p.datasets}`
		],
		['Python', p.python],
		[t('evals.scoredAt'), Number.isFinite(scoredAt) ? dateTime(scoredAt) : p.created_at],
		[t('evals.command'), p.command]
	]);

	/** A value as the pane shows its kind: numbers grouped. */
	const shown = (value: string | number | boolean) =>
		typeof value === 'number' ? formatValue(value) : String(value);

	const tasks = $derived(itemTasks(results));

	// The version it scored, as a link; a run Flock didn't link shows the model as written.
	const scored = $derived(models?.scored?.[0] ?? null);
	// A column that's all zeros says nothing: shown only when a task lost tokens.
	const truncated = $derived(results.tasks.some((t) => t.truncation.docs > 0));

	// Suites over tasks, column for column: a suite's score sits above its tasks' scores. Both
	// tables share these tracks; a suite's dataset column stays empty.
	// Names take what they need first (as far as the page lets them); the dataset the rest.
	const NAME_W = 'minmax(10rem,max-content)';
	const SCORE_W = '5.5rem';
	const METRIC_W = '8.5rem';
	const COUNT_W = '5.5rem';
	const DATASET_W = 'minmax(0,1fr)';
	const CUT_W = '6rem';
	const suiteColumns = $derived<Column[]>([
		{ id: 'name', label: t('evals.suite'), width: NAME_W },
		{ id: 'score', label: t('evals.score'), align: 'end', width: SCORE_W },
		{ id: 'metric', label: t('evals.metric'), width: METRIC_W, from: 'sm' },
		{ id: 'members', label: t('evals.members'), align: 'end', width: COUNT_W, from: 'sm' },
		{ id: 'dataset', label: t('evals.dataset'), quiet: true, width: DATASET_W, from: 'md' },
		...(truncated
			? [{ id: 'cut', label: t('evals.docsCut'), quiet: true, width: CUT_W, from: 'sm' as const }]
			: [])
	]);
	const taskColumns = $derived<Column[]>([
		{ id: 'name', label: t('evals.task'), width: NAME_W },
		{ id: 'score', label: t('evals.score'), align: 'end', width: SCORE_W },
		{ id: 'metric', label: t('evals.primaryMetric'), width: METRIC_W, from: 'sm' },
		{ id: 'docs', label: t('evals.docs'), align: 'end', width: COUNT_W, from: 'sm' },
		{ id: 'dataset', label: t('evals.dataset'), width: DATASET_W, from: 'md' },
		...(truncated
			? [
					{
						id: 'cut',
						label: t('evals.docsCut'),
						align: 'end' as const,
						width: CUT_W,
						from: 'sm' as const
					}
				]
			: [])
	]);
	type Suite = EvalResults['suites'][number];
	type Task = EvalResults['tasks'][number];
</script>

<!-- A suite's or task's name; its hash in the hint, a copy away on hover. -->
{#snippet name(text: string, hash: string, element: string)}
	<span class="flex min-w-0 items-center gap-1">
		<span
			class="truncate"
			{@attach hint(t('evals.nameAndHash', { name: text, hash: hash.slice(0, 12) }))}>{text}</span
		>
		<CopyButton
			text={hash}
			label={t('evals.copyHash')}
			size="icon-xs"
			class="relative z-1 -my-1 flex-none opacity-0 group-hover/row:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100"
		/>
		<CommentAnchor {element} row={text} where={text} />
	</span>
{/snippet}

{#snippet suiteCell(s: Suite, col: string)}
	{#if col === 'name'}
		{@render name(s.suite, s.suite_hash, 'results/suites')}
	{:else if col === 'score'}
		<span
			class={s.score == null ? 'text-faint' : undefined}
			{@attach hint(s.score == null ? t('evals.noSuiteScore') : String(s.score))}
			>{formatScore(s.score, s.metric)}</span
		>
	{:else if col === 'metric'}
		<span class="text-muted-foreground" {@attach hint(s.metric ?? t('evals.memberMetrics'))}
			>{s.metric ?? t('evals.primary')}</span
		>
	{:else if col === 'members'}
		<span {@attach hint(s.members.join(', '))}>{s.members.length}</span>
	{/if}
{/snippet}

{#snippet taskCell(task: Task, col: string)}
	{@const value = task.metrics[task.primary_metric]}
	{#if col === 'name'}
		{@render name(task.task, task.task_hash, 'results/tasks')}
	{:else if col === 'score'}
		<span
			class={value == null ? 'text-faint' : undefined}
			{@attach hint(value == null ? t('evals.notFinite') : String(value))}
			>{formatScore(value, task.primary_metric)}</span
		>
	{:else if col === 'metric'}
		<span class="text-muted-foreground">{task.primary_metric}</span>
	{:else if col === 'docs'}
		{task.limit != null
			? t('evals.docsLimited', { n: task.num_docs, limit: task.limit })
			: task.num_docs}
	{:else if col === 'dataset'}
		<span
			class="block truncate text-muted-foreground"
			{@attach hint(
				`${task.dataset.repo}@${task.dataset.revision} ${task.dataset.subset ?? ''} ${task.dataset.split}`
			)}
		>
			{#if task.dataset.private}
				<Icon name="lock" size="sm" class="mr-1 inline" aria-label={t('evals.privateDataset')} />
			{/if}
			{task.dataset.repo}{task.dataset.subset ? ` · ${task.dataset.subset}` : ''}
		</span>
	{:else}
		<span
			class={!task.truncation.docs ? 'text-faint' : undefined}
			{@attach hint(t('evals.docsCutHint'))}>{task.truncation.docs}</span
		>
	{/if}
{/snippet}

<div class="@container absolute inset-0 overflow-y-auto">
	{#if !RESULT_SCHEMAS.includes(results.schema_version)}
		<EmptyState
			title={t('evals.unreadSchema', { schema: results.schema_version })}
			description={t('evals.readSchemas', { schemas: RESULT_SCHEMAS.join(', ') })}
		/>
	{:else}
		<div class="grid grid-cols-[minmax(0,1fr)] pb-16 text-body">
			<p class="flex flex-wrap items-center gap-x-2 gap-y-1 px-5 pt-5 text-muted-foreground">
				{t('evals.scored')}
				{#if scored}
					<a
						class="inline-flex items-center gap-1 text-link underline-offset-3 hover:underline"
						href={versionHref(
							{ org: scored.org ?? run.entity, project: scored.project ?? null },
							scored.name,
							scored.number
						)}
						{@attach hint(`${scored.model}@${scored.number}`)}
					>
						<Icon name="box" size="sm" />{scored.project
							? scored.model
							: scored.name}@{scored.number}
					</a>
				{:else}
					<span class="min-w-0 break-all text-foreground">{p.model}</span>
				{/if}
				{#if p.model_digest}
					<span aria-hidden="true">·</span>
					<span class="font-mono text-small" {@attach hint(p.model_digest)}
						>{p.model_digest.slice(0, 12)}</span
					>
				{/if}
				{#if Number.isFinite(scoredAt)}
					<span aria-hidden="true">·</span>
					<span {@attach hint(dateTime(scoredAt))}>{relativeTime(scoredAt, Date.now() / 1000)}</span
					>
				{/if}
			</p>

			{#if results.suites.length}
				<section class="pt-4" aria-label={t('evals.suites')}>
					<DataTable
						columns={suiteColumns}
						rows={results.suites}
						key={(s) => s.suite}
						cell={suiteCell}
						dense
						label={t('evals.suites')}
					/>
				</section>
			{/if}

			<section class="pt-6" aria-label={t('evals.tasks')}>
				<DataTable
					columns={taskColumns}
					rows={results.tasks}
					key={(t) => t.task}
					cell={taskCell}
					dense
					label={t('evals.tasks')}
				/>
			</section>

			{#if tasks.length}
				<section class="px-5 pt-6" aria-label={t('evals.items')}>
					<!-- Text came with schema 11: an older run's items can't be read, only scored again. -->
					{#if results.schema_version < ITEMS_SCHEMA}
						<p class="text-muted-foreground">
							{t('evals.itemsWithoutText', { schema: results.schema_version })}
						</p>
					{:else}
						<!-- Run ids are per project: a run of another project is another list. -->
						{#key `${run.entity}/${run.project}/${run.id}`}
							<EvalItems
								entity={run.entity}
								project={run.project}
								run={run.id}
								sides={[t('evals.thisRun')]}
								bleed
								{tasks}
								keeps={runKeeps()}
								{view}
								{onview}
							/>
						{/key}
					{/if}
				</section>
			{/if}

			<section class="pt-6" aria-labelledby="results-provenance">
				<h2
					id="results-provenance"
					class="mb-2 w-fit px-5 text-large font-medium"
					{@attach hint(
						t('evals.provenanceHint', {
							schema: results.schema_version,
							run: run.display_name ?? run.id
						})
					)}
				>
					{t('evals.provenance')}
				</h2>
				<!-- The list tables' rows: to the page's edges, 36px, the label muted, the value in the
				     shared formats so it reads as the pane's Config does. -->
				<dl class="border-t border-divider text-body">
					{#each provenance as [label, value] (label)}
						{#if value != null}
							<div
								class="grid min-h-9 grid-cols-[8rem_minmax(0,1fr)] items-baseline gap-x-5 border-b border-divider px-5 py-2 hover:bg-muted sm:grid-cols-[15rem_minmax(0,1fr)]"
							>
								<dt class="text-muted-foreground">{label}</dt>
								<dd class="min-w-0 font-mono text-small break-words">{shown(value)}</dd>
							</div>
						{/if}
					{/each}
				</dl>
			</section>
		</div>
	{/if}
</div>
