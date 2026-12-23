<script lang="ts">
	import { Checkbox, Chip, hint } from '@cerulean-works/ui';
	import { page as appPage } from '$app/state';
	import type { EvalTableRow } from '#lib/eval-table.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { EvalsView } from '#lib/evals-view.svelte.ts';
	import { runHref } from '#lib/workspace/url.ts';
	import { getWorkspace } from '#lib/workspace/workspace.svelte.ts';
	import CommentAnchor from './comments/CommentAnchor.svelte';
	import Message from './Message.svelte';
	import SuiteTable from './SuiteTable.svelte';

	/** The project's Evals preset: the page's eval runs on the shared suite table (E24). */
	let { view }: { view: EvalsView } = $props();

	const ws = getWorkspace();
	/** Outside the org nothing can be changed, so nothing is selected (D116). */
	const readonly = $derived(appPage.data.shell?.access === 'public');
	const table = $derived(view.table);

	type Row = EvalTableRow & { key: string };
	const rows = $derived<Row[]>(view.rows.map((r) => ({ ...r, key: String(r.row) })));

	let suites = $state<SuiteTable<Row>>();
	/** Open the suites above a suite's column, then scroll it to just past the run names. */
	export function scrollToColumn(key: string) {
		return suites?.scrollToColumn(key.slice('summary.suites/'.length));
	}
</script>

{#snippet name(row: Row)}
	{@const run = ws.page.runs[row.row]}
	<span class="flex items-center gap-2.5">
		{#if !readonly}
			<Checkbox
				checked={ws.selected.has(run.id)}
				onCheckedChange={() => ws.toggleSelected(row.row)}
				aria-label={t('evals.select', { name: ws.nameOf(row.row) })}
			/>
		{/if}
		<a
			class="max-w-80 truncate"
			href={runHref(ws.meta.entity, ws.meta.project, run.id)}
			data-sveltekit-preload-data="tap">{ws.nameOf(row.row)}</a
		>
		<CommentAnchor element="evals" run={run.id} where={ws.nameOf(row.row)} />
		{#if row.instruct}
			<span class="inline-flex" {@attach hint(t('evals.instructHint'))}>
				<Chip label={t('evals.instruct')} />
			</span>
		{/if}
		{#if row.bos}
			<span class="inline-flex" {@attach hint(t('evals.bosHint'))}>
				<Chip label="BOS" />
			</span>
		{/if}
		{#if row.device}
			<Chip label={row.device.replace(/^NVIDIA /, '')} />
		{/if}
		{#if row.differs.length}
			<span
				class="inline-flex"
				{@attach hint(t('evals.otherSettingsHint', { settings: row.differs.join(', ') }))}
			>
				<Chip label={t('evals.otherSettings')} dot="var(--state-preempting)" />
			</span>
		{/if}
	</span>
{/snippet}

{#snippet empty()}
	<p class="m-4 max-w-[68ch] bg-card px-4 py-6 text-body text-muted-foreground">
		<Message text={t('evals.noSuiteScores')}>
			{#snippet code(inner)}<code class="font-mono text-small text-foreground">{inner}</code
				>{/snippet}
		</Message>
	</p>
{/snippet}

<SuiteTable
	bind:this={suites}
	{table}
	shown={view.shown}
	{rows}
	open={view.open}
	sort={view.sort}
	onsort={(key) => view.sortBy(key)}
	nameHeader={t('common.run')}
	meanCaption={t('evals.suiteCount', { n: table.meanOver.length })}
	meanHelp={t('evals.meanOfSuites', {
		suites: table.meanOver.length,
		runs: table.rows.length - view.others
	})}
	{name}
	{empty}
/>
