<script lang="ts">
	import {
		Button,
		EmptyState,
		Icon,
		ViewBar,
		type DataTableColumn,
		type ViewFilter
	} from '@cerulean-works/ui';
	import CodeSample from '#lib/components/CodeSample.svelte';
	import ColumnFilter, { type FilterValue } from '#lib/components/ColumnFilter.svelte';
	import BudgetPanel from '#lib/components/home/BudgetPanel.svelte';
	import CreditsPanel from '#lib/components/home/CreditsPanel.svelte';
	import LatestRuns from '#lib/components/home/LatestRuns.svelte';
	import PublicOrg from '#lib/components/home/PublicOrg.svelte';
	import ListPage from '#lib/components/ListPage.svelte';
	import Message from '#lib/components/Message.svelte';
	import ProjectDialog from '#lib/components/ProjectDialog.svelte';
	import WandbKeyCreator from '#lib/components/WandbKeyCreator.svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { pollFeed, RUN_STATES, type RunFilters } from '#lib/data/feed.svelte.ts';
	import { wandbSnippet } from '#lib/snippets.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { FeedItem } from '#lib/types.ts';
	import { valuesChip } from '#lib/workspace/filters.ts';
	import type { PageProps } from './$types';

	let { data, params }: PageProps = $props();

	$effect(() => pollFeed());

	// The columns that filter the list, by column id, and the URL param each sets.
	const FILTERED: Record<string, { key: keyof RunFilters; label: string }> = {
		owner: { key: 'owner', label: t('home.owner') },
		project: { key: 'project', label: t('common.project') },
		state: { key: 'state', label: t('home.state') },
		group: { key: 'group', label: t('common.group') },
		job: { key: 'job_type', label: t('home.jobType') },
		gpus: { key: 'gpu', label: t('home.gpus') }
	};
	const filtering = $derived(Object.values(data.filters).some((v) => v.length));

	// Nothing logged yet: how to log the first run, instead of an empty table.
	const fresh = $derived(!filtering && !data.feed?.items.length);

	function setParams(changes: Record<string, string | null>) {
		const url = new URL(page.url.href);
		for (const [key, value] of Object.entries(changes)) {
			if (value === null) url.searchParams.delete(key);
			else url.searchParams.set(key, value);
		}
		// eslint-disable-next-line svelte/no-navigation-without-resolve -- this page, other params
		void goto(url, { replace: true, reset: false });
	}
	function setFilter(key: keyof RunFilters, values: string[]) {
		setParams({
			[key]: values.length ? values.join(',') : null,
			// Home's old "my runs" link folds into the Owner filter.
			...(key === 'owner' && { runs: null })
		});
	}

	const person = (id: string) => data.members.find((m) => String(m.id) === id);
	const named = (key: keyof RunFilters, value: string) =>
		key === 'owner'
			? value === 'me'
				? t('home.me')
				: (person(value)?.name ?? t('home.someone', { id: value }))
			: key === 'state'
				? (RUN_STATES.find((s) => s.value === value)?.label ?? value)
				: value;

	/** A column's choices, with how many of the org's runs have each. */
	function valuesOf(key: keyof RunFilters): FilterValue[] {
		const facets = data.facets?.[key] ?? [];
		if (key === 'state') {
			const runs = (...states: string[]) =>
				facets.filter((f) => states.includes(String(f.value))).reduce((n, f) => n + f.runs, 0);
			return RUN_STATES.map((st) => ({
				value: st.value,
				label: st.label,
				count: st.value === 'failed' ? runs('failed', 'crashed') : runs('finished'),
				dot: st.value === 'failed' ? 'bg-state-failed' : 'bg-state-finished'
			}));
		}
		const values = facets.map((f) => {
			const value = String(f.value);
			const who = key === 'owner' ? person(value) : undefined;
			return { value, label: named(key, value), count: f.runs, person: who };
		});
		return key === 'owner' ? [{ value: 'me', label: t('home.me') }, ...values] : values;
	}

	// The filters in effect, one chip each in the view bar; the cross drops one.
	const chips = $derived(
		Object.values(FILTERED)
			.filter(({ key }) => data.filters[key].length)
			.map(({ key, label }): ViewFilter => {
				const parts = valuesChip(
					label,
					data.filters[key].map((v) => named(key, v))
				);
				return {
					id: key,
					field: parts.label,
					op: parts.op,
					value: parts.value,
					onremove: () => setFilter(key, [])
				};
			})
	);

	const clearFilters = () =>
		setParams({
			...Object.fromEntries(Object.values(FILTERED).map((f) => [f.key, null])),
			runs: null
		});

	let creating = $state(false);
</script>

<svelte:head>
	<title>{t('common.runs')} · {data.org.display_name}</title>
</svelte:head>

{#snippet actions()}
	<!-- The org's month: one line here, its breakdown on request (on a phone, above the list). -->
	{#if data.credits}
		{#await data.credits then credits}
			{#if credits}
				<CreditsPanel {credits} thisMonth={data.thisMonth} class="max-sm:hidden" />
			{/if}
		{/await}
	{:else if data.budget}
		<BudgetPanel
			budget={data.budget}
			thisMonth={data.thisMonth}
			admin={data.shell.access === 'admin'}
			class="max-sm:hidden"
		/>
	{/if}
{/snippet}

{#snippet head(c: DataTableColumn<FeedItem>)}
	<!-- The slurm dashboard's header: the label, then a funnel that shows on hover and stays,
	     filled, while the column filters the list. The list is newest first: Updated carries
	     the arrow (it can't sort by other columns). -->
	{@const f = FILTERED[c.id]}
	<span class="group/h flex w-full items-center gap-1.5">
		<span class={['min-w-0 flex-1 truncate', c.align === 'end' && 'text-right']}>{c.label}</span>
		{#if c.id === 'started'}
			<span class="grid size-4 flex-none place-items-center">
				<Icon
					name="arrow-down"
					size="xs"
					class="text-foreground"
					aria-label={t('home.newestFirst')}
				/>
			</span>
		{/if}
		{#if f}
			<ColumnFilter
				label={f.label}
				active={data.filters[f.key].length > 0}
				values={valuesOf(f.key)}
				selected={data.filters[f.key]}
				onselect={(values) => setFilter(f.key, values)}
				onclear={() => setFilter(f.key, [])}
			/>
		{/if}
	</span>
{/snippet}

{#snippet toolbar()}
	<ViewBar filters={chips} onclear={clearFilters} />
{/snippet}

<ListPage
	title={data.outside ? data.org.display_name : t('common.runs')}
	actions={data.outside ? undefined : actions}
	toolbar={chips.length ? toolbar : undefined}
>
	{#snippet badges()}
		{#if data.outside}<span class="text-muted-foreground max-sm:hidden"
				>{t('shell.publicProjects')}</span
			>{/if}
	{/snippet}

	{#if data.outside}
		<PublicOrg org={params.entity} projects={data.shell.projects} now={data.now} />
	{:else if fresh || !data.feed}
		<EmptyState title={t('home.firstRun')} description={t('home.firstRunBody')}>
			<ol class="grid gap-7">
				<li class="grid gap-2.5">
					<p class="flex items-baseline gap-2.5">
						<span class="step">1</span>{t('home.installSdk')}
					</p>
					<CodeSample lang="bash" code="pip install wandb" />
				</li>
				<li class="grid gap-2.5">
					<p class="flex items-baseline gap-2.5">
						<span class="step">2</span>
						<span>
							<Message text={t('home.logIn', { url: data.flockUrl })}>
								{#snippet url(inner)}<span class="font-mono text-[0.9em]">{inner}</span>{/snippet}
							</Message>
						</span>
					</p>
					<WandbKeyCreator />
				</li>
				<li class="grid gap-2.5">
					<p class="flex items-baseline gap-2.5">
						<span class="step">3</span>{t('home.logRunTo', { org: data.org.display_name })}
					</p>
					<CodeSample lang="python" code={wandbSnippet(params.entity, 'my-project')} />
				</li>
			</ol>
			{#snippet actions()}
				<Button variant="ghost" onclick={() => (creating = true)} icon="plus">
					{t('home.createEmptyProject')}
				</Button>
			{/snippet}
		</EmptyState>
	{:else}
		{@const feed = data.feed}
		{#if data.credits}
			{#await data.credits then credits}
				{#if credits}
					<CreditsPanel {credits} thisMonth={data.thisMonth} class="mx-3 mt-2 sm:hidden" />
				{/if}
			{/await}
		{:else if data.budget}
			<BudgetPanel
				budget={data.budget}
				thisMonth={data.thisMonth}
				admin={data.shell.access === 'admin'}
				class="mx-3 mt-2 sm:hidden"
			/>
		{/if}
		{#key JSON.stringify(data.query)}
			<LatestRuns
				first={() => feed}
				query={data.query}
				now={data.now}
				mine={data.mine}
				{head}
				empty={filtering ? t('home.noRunsMatch') : t('home.noRuns')}
				onclear={filtering ? clearFilters : undefined}
			/>
		{/key}
	{/if}
</ListPage>

{#if !data.outside}<ProjectDialog bind:open={creating} entity={params.entity} />{/if}

<style>
	/* The steps' numbers: small, quiet and the same width, so the step text lines up. */
	.step {
		display: inline-grid;
		flex: none;
		place-items: center;
		width: 1.25rem;
		height: 1.25rem;
		border-radius: 9999px;
		background: var(--muted);
		color: var(--muted-foreground);
		font-size: 12px;
		font-variant-numeric: tabular-nums;
		transform: translateY(-1px);
	}
</style>
