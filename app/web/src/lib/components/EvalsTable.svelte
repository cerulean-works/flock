<script lang="ts">
	import { Checkbox, Chip, hint } from '@cerulean-works/ui';
	import { page as appPage } from '$app/state';
	import type { EvalTableRow } from '#lib/eval-table.ts';
	import type { EvalsView } from '#lib/evals-view.svelte.ts';
	import { runHref } from '#lib/workspace/url.ts';
	import { getWorkspace } from '#lib/workspace/workspace.svelte.ts';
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
				aria-label="Select {ws.nameOf(row.row)}"
			/>
		{/if}
		<a
			class="max-w-80 truncate underline-offset-3 hover:text-link hover:underline"
			href={runHref(ws.meta.entity, ws.meta.project, run.id)}
			data-sveltekit-preload-data="tap"
			{@attach hint(ws.nameOf(row.row))}>{ws.nameOf(row.row)}</a
		>
		{#if row.instruct}
			<span
				class="inline-flex"
				{@attach hint('Instruction-tuned: scored with the same raw prompts, no chat template')}
			>
				<Chip label="Instruct" />
			</span>
		{/if}
		{#if row.bos}
			<span class="inline-flex" {@attach hint('Scored with a BOS token, as its model family asks')}>
				<Chip label="BOS" />
			</span>
		{/if}
		{#if row.device}
			<Chip label={row.device.replace(/^NVIDIA /, '')} />
		{/if}
		{#if row.differs.length}
			<span
				class="inline-flex"
				{@attach hint(`Scored with another ${row.differs.join(', ')} than most runs: not ranked`)}
			>
				<Chip label="Other settings" dot="var(--state-preempting)" />
			</span>
		{/if}
	</span>
{/snippet}

{#snippet empty()}
	<p class="m-4 max-w-[68ch] bg-card px-4 py-6 text-body text-muted-foreground">
		No run on this page has a suite score. Eval runs logged with
		<code class="font-mono text-[0.95em] text-foreground">flock eval log</code> show here, one row each.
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
	nameHeader="Run"
	meanCaption="{table.meanOver.length} suite{table.meanOver.length === 1 ? '' : 's'}"
	meanHelp="A convenience order: the mean of a run's ranks over the {table.meanOver
		.length} top suites shown, accuracy and bits per byte alike, among the {table.rows.length -
		view.others} runs on this page scored alike; 1 is best. No result rests on it."
	{name}
	{empty}
/>
