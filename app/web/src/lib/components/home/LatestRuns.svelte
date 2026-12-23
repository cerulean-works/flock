<script lang="ts">
	import {
		Avatar,
		DataTable,
		EmptyState,
		StateMark,
		hint,
		listKeys,
		type DataTableColumn
	} from '@cerulean-works/ui';
	import { pageKeymap } from '#lib/palette/context.svelte.ts';
	import InlinePager from '#lib/components/InlinePager.svelte';
	import { FEED_SIZES, FeedPages } from '#lib/data/feed-pages.svelte.ts';
	import { FeedPager } from '#lib/data/feed.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { FeedItem, FeedPage } from '#lib/types.ts';
	import type { Snippet } from 'svelte';
	import { dateTime, duration, gpus, relativeTime, stateLabel } from '#lib/utils.ts';
	import { runHref } from '#lib/workspace/url.ts';
	import { pagePalette } from '#lib/palette/context.svelte.ts';
	import { runsSource } from '#lib/palette/runs.svelte.ts';

	interface Props {
		/** The newest runs, from the page load (polling refreshes it). */
		first: () => FeedPage;
		query: Record<string, string>;
		now: number;
		empty: string;
		/** Only the viewer's runs: the phone's avatar would repeat their face. */
		mine?: boolean;
		/** Filters are in force: an empty list offers to clear them. */
		onclear?: () => void;
		/** A header cell's content (the Owner, Project and State filters). */
		head?: Snippet<[DataTableColumn<FeedItem>]>;
	}

	let { first, query, now, empty: emptyText, mine = false, onclear, head }: Props = $props();

	// svelte-ignore state_referenced_locally
	const pager = new FeedPager(first, query);

	// Who, then which run, then what it is; narrower tables drop group and tags, then the job
	// type, GPUs and runtime, then the state, then the project. The Owner column stays even on
	// one person's runs: its header is where the filter changes. The feed is newest first and
	// pages from the server, so no column sorts (none has a `value`).
	const all: DataTableColumn<FeedItem>[] = [
		{ id: 'owner', label: t('home.owner'), cell: owner, from: 'sm' },
		{ id: 'run', label: t('common.run'), cell: run, hideable: false },
		{ id: 'project', label: t('common.project'), cell: project, from: 'sm' },
		{ id: 'state', label: t('home.state'), cell: state, from: 'md' },
		{ id: 'group', label: t('common.group'), cell: group, from: '2xl' },
		{ id: 'job', label: t('home.jobType'), cell: job, from: 'xl' },
		{ id: 'tags', label: t('common.tags'), cell: tags, from: '2xl' },
		{ id: 'gpus', label: t('home.gpus'), cell: gpuCell, from: 'lg' },
		{ id: 'runtime', label: t('home.runtime'), cell: runtime, from: 'lg', align: 'end' },
		{ id: 'started', label: t('common.updated'), cell: started, align: 'end' }
	];
	// One row per run, its latest state.
	const pages = new FeedPages(pager, (item) => !!item.run);
	// Group, job type and tags show only once a run in view has one.
	const filled: Record<string, (item: FeedItem) => unknown> = {
		group: (item) => item.run!.group,
		job: (item) => item.run!.job_type,
		tags: (item) => item.run!.tags.length
	};
	const columns = $derived(
		all.filter((c) => !filled[c.id] || pages.shown.some((item) => item.run && filled[c.id](item)))
	);
	// A page short of rows (merged events) loads more before it shows.
	$effect(() => {
		void pages.fill();
	});
	// ⌘K jumps to the runs listed, each with its project.
	const palette = pagePalette();
	$effect(() =>
		palette.source(
			runsSource(() =>
				pages.shown
					.filter((item) => item.run)
					.map((item) => ({
						label: item.run!.display_name ?? item.run!.id,
						href: runHref(item.org, item.project, item.run!.id),
						project: item.project
					}))
			)
		)
	);
	// J, K, Enter, X and / on the table's rows; the ? sheet lists them while it shows.
	const keymap = pageKeymap();
</script>

{#snippet owner(item: FeedItem)}
	{#if item.actor}
		<span class="flex min-w-0 items-center gap-2" {@attach hint(item.actor.name)}>
			<Avatar name={item.actor.name} src={item.actor.avatar_url} size="xs" decorative />
			<span class="truncate">{item.actor.name}</span>
		</span>
	{:else}
		<span class="text-faint">–</span>
	{/if}
{/snippet}

<!-- Read against the table's width, as its columns are: on a narrow table the owner's avatar
     leads the run's cell, and the state's mark follows it. -->
{#snippet run(item: FeedItem)}
	{@const run = item.run!}
	<span class="flex min-w-0 items-center gap-2">
		{#if item.actor && !mine}
			<Avatar
				name={item.actor.name}
				src={item.actor.avatar_url}
				size="xs"
				class="@min-[640px]:hidden"
			/>
		{/if}
		<span class="truncate group-hover/row:text-link">{run.display_name ?? run.id}</span>
		<span class="flex-none @min-[768px]:hidden">
			<StateMark state={run.state} label={stateLabel(run.state)} dot class="@min-[640px]:hidden" />
			<StateMark state={run.state} label={stateLabel(run.state)} class="@max-[640px]:hidden" />
		</span>
	</span>
{/snippet}

{#snippet project(item: FeedItem)}
	<span class="truncate text-muted-foreground">{item.project}</span>
{/snippet}

{#snippet state(item: FeedItem)}<StateMark
		state={item.run!.state}
		label={stateLabel(item.run!.state)}
	/>{/snippet}

{#snippet group(item: FeedItem)}
	<span class="truncate text-muted-foreground" {@attach hint(item.run!.group ?? undefined)}
		>{item.run!.group ?? ''}</span
	>
{/snippet}

{#snippet job(item: FeedItem)}
	<span class="truncate text-muted-foreground">{item.run!.job_type ?? ''}</span>
{/snippet}

{#snippet tags(item: FeedItem)}
	{@const tags = item.run!.tags}
	<span
		class="truncate text-muted-foreground"
		{@attach hint(tags.length ? tags.join(', ') : undefined)}>{tags.join(', ')}</span
	>
{/snippet}

{#snippet gpuCell(item: FeedItem)}
	<span class="truncate text-muted-foreground"
		>{gpus(item.run!.gpu_type, item.run!.gpu_count) ?? '–'}</span
	>
{/snippet}

{#snippet runtime(item: FeedItem)}
	<span class="text-muted-foreground">{duration(item.run!.runtime)}</span>
{/snippet}

{#snippet started(item: FeedItem)}
	<span class="text-muted-foreground" {@attach hint(dateTime(item.at))}>
		{relativeTime(item.at, now)}
	</span>
{/snippet}

<DataTable
	{@attach listKeys({ keymap })}
	class="@container min-h-0 flex-1"
	{columns}
	rows={pages.shown}
	key={(item) => item.id}
	href={(item) => runHref(item.org, item.project, item.run!.id)}
	rowLabel={(item) => item.run?.display_name ?? item.run?.id ?? item.id}
	label={t('home.latestRuns')}
	{onclear}
	{head}
>
	{#snippet empty()}<EmptyState compact title={emptyText} />{/snippet}
</DataTable>

{#if pages.hasPrev || pages.hasNext || pages.rows.length > FEED_SIZES[0]}
	<!-- Over the table's foot, on the page's left edge: the table runs on under it (its last rows
	     scroll clear), so no band crops it. ListPage's <main> is the box it sits in. -->
	<div class="absolute bottom-3.5 left-5 z-5 w-fit">
		<InlinePager
			label={t('home.runPages')}
			from={pages.from}
			to={pages.from + pages.shown.length - 1}
			total={pages.total}
			onprev={pages.hasPrev ? pages.prev : undefined}
			onnext={pages.hasNext ? pages.next : undefined}
			pending={pager.loading}
			failed={pager.failed}
			size={pages.size}
			sizes={FEED_SIZES}
			sizeLabel={t('home.runsPerPage')}
			onsize={pages.resize}
		/>
	</div>
{/if}
