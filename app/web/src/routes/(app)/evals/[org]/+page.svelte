<script lang="ts">
	import {
		Button,
		Checkbox,
		Chip,
		ConfirmDialog,
		DropdownMenu,
		EmptyState,
		hint,
		toast
	} from '@cerulean-works/ui';
	import { SvelteSet } from 'svelte/reactivity';
	import { goto } from '$app/navigation';
	import SuiteTable, { type SuiteRow } from '#lib/components/SuiteTable.svelte';
	import BoardGrid from '#lib/components/evals/BoardGrid.svelte';
	import BoardDialog from '#lib/components/evals/BoardDialog.svelte';
	import EvalsHeader from '#lib/components/evals/EvalsHeader.svelte';
	import HeadlineMenu from '#lib/components/evals/HeadlineMenu.svelte';
	import RunPicker from '#lib/components/run/RunPicker.svelte';
	import { ROW_MENU_TRIGGER } from '#lib/components/RowMenu.svelte';
	import { shownSuites, sortSuiteRows, type SuiteSort } from '#lib/eval-table.ts';
	import { t } from '#lib/i18n/index.ts';
	import {
		evalsCompareHref,
		evalsHref,
		modelName,
		trainingLabel,
		type BoardEntry,
		type BoardRow,
		type Side
	} from '#lib/leaderboard.ts';
	import { pins } from '#lib/leaderboard-pins.svelte.ts';
	import { relativeTime } from '#lib/utils.ts';
	import { runHref } from '#lib/workspace/url.ts';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();
	const org = $derived(data.org);
	const board = $derived(data.board);
	/** The named board shown (041); null on the org's own board of pinned runs. */
	const named = $derived(board.board);

	/** A board row as the table draws it: the model's row, or one of its older runs under it. */
	type Row = SuiteRow & { entry: BoardEntry; model: BoardRow; other: boolean };
	const keyOf = (e: Pick<BoardEntry, 'project' | 'run'>) => `${e.project}/${e.run}`;
	// An in-loop row is scored on fewer docs, so its hashes never match the bank's: it is
	// ranked all the same (E11) and shows its scores, its label saying how they were scored.
	const cellsOf = (e: BoardEntry): SuiteRow['cells'] =>
		Object.fromEntries(
			Object.entries(e.cells).map(([k, c]) => [
				k,
				{
					value: c.value,
					rank: c.rank,
					heat: c.heat,
					otherHash: e.source === 'training' ? null : c.other_hash
				}
			])
		);

	// Every column one could open to: the shown ones (headline or top suites), and each scored
	// suite, so a suite opens to its members as in the project's Evals.
	const table = $derived({
		columns: {
			...board.suites,
			...Object.fromEntries(board.columns.map((c) => [c.key, c]))
		},
		top: board.columns.map((c) => c.key)
	});
	const open = new SvelteSet<string>();
	const shown = $derived(shownSuites(table, open));

	// Flock orders the rows by mean rank, or on a named board by its key column (best first) when
	// that column has a score; a header sorts them here.
	// From the column's name, not the board's object: a reload after a pin keeps a clicked sort.
	const keyColumn = $derived(board.ordered_by);
	let sort = $derived<SuiteSort>({ key: keyColumn ? `suite/${keyColumn}` : 'mean', best: true });
	const sortBy = (key: string) =>
		(sort = sort?.key === key ? { key, best: !sort.best } : { key, best: true });

	/** Models whose older runs are open under them. */
	const expanded = new SvelteSet<string>();
	/** Eval runs scored on other settings than most: hidden unless asked for (D212). */
	let showOther = $state(false);

	const rows = $derived.by(() => {
		const top = (showOther ? [...board.rows, ...board.other_settings] : board.rows).map(
			(model): Row => ({
				key: keyOf(model),
				cells: cellsOf(model),
				meanRank: model.mean_rank,
				entry: model,
				model,
				other: board.other_settings.includes(model)
			})
		);
		const sorted = sortSuiteRows(top, sort, table, (r) => modelName(r.entry));
		return sorted.flatMap((row) => [
			row,
			...(expanded.has(row.key)
				? row.model.older.map((entry): Row => ({
						key: `${row.key}>${keyOf(entry)}`,
						cells: cellsOf(entry),
						meanRank: null,
						sub: true,
						entry,
						model: row.model,
						other: false
					}))
				: [])
		]);
	});

	/**
	 * The row Compare with leader pairs another with: the best by mean rank, or on a named board
	 * ordered by its key column the best there (Flock sends the rows in that order).
	 */
	const leader = $derived(
		board.rows.find((r) => (keyColumn ? r.cells[keyColumn]?.rank != null : r.mean_rank !== null)) ??
			null
	);

	// Ticked rows (keys of their runs), for Compare and Remove on several.
	const selected = new SvelteSet<string>();
	const sideOf = (e: BoardEntry): Side => ({ project: e.project, run: e.run, step: e.step });
	const entryOf = (key: string) => rows.find((r) => keyOf(r.entry) === key)?.entry ?? null;

	/** What a row's menu acts on: the selection when the row is one of several ticked. */
	function menuEntries(row: Row): BoardEntry[] {
		const key = keyOf(row.entry);
		if (selected.size > 1 && selected.has(key))
			return [...selected].flatMap((k) => entryOf(k) ?? []);
		return [row.entry];
	}

	const compare = (a: BoardEntry, b: BoardEntry | null) =>
		goto(evalsCompareHref(org, sideOf(a), b ? sideOf(b) : null));

	// Only a run someone added can be removed: one that names a board in its config stays.
	const remove = (entries: BoardEntry[]) => {
		const added = entries.filter((e) => e.added);
		for (const e of added) selected.delete(keyOf(e));
		return pins.set(
			org,
			added.map((e) => ({ project: e.project, run: e.run, name: modelName(e) })),
			false,
			named?.name
		);
	};

	// Ticks, opened rows and opened columns belong to the board they were made on: its name, not
	// its object, which every reload replaces.
	const boardName = $derived(named?.name ?? null);
	$effect(() => {
		void boardName;
		selected.clear();
		expanded.clear();
		open.clear();
	});

	/** The org's own page with boards: all of them at a glance, unless the long table is asked for. */
	let allColumns = $state(false);
	const overview = $derived(
		!named && data.groups.length > 0 && board.rows.length > 0 && !allColumns
	);

	let creating = $state(false);
	let editing = $state(false);
	let deleting = $state(false);
	async function deleteBoard(name: string) {
		const res = await fetch(
			`/api/orgs/${encodeURIComponent(org)}/leaderboard/boards/${encodeURIComponent(name)}`,
			{ method: 'DELETE' }
		);
		if (!res.ok) throw new Error(t('evals.flockResponded', { status: res.status }));
		toast.success(t('leaderboard.deleted', { name }));
		await goto(evalsHref(org), { invalidateAll: true });
	}

	// A right-click opens the row's menu where it was.
	let menuAt = $state<{ x: number; y: number; row: Row } | null>(null);
	let menuOpen = $state(false);
	function onrowmenu(row: Row, e: MouseEvent) {
		e.preventDefault();
		menuAt = { x: e.clientX, y: e.clientY, row };
		menuOpen = true;
	}

	const now = Date.now() / 1000;
	const pinnedKeys = $derived(
		new Set(
			[...board.rows, ...board.other_settings]
				.flatMap((r) => [r, ...r.older])
				.filter((e) => e.added)
				.map(keyOf)
		)
	);
</script>

<svelte:head>
	<title>{named ? `${named.name} · ` : ''}{t('evals.leaderboard')} · {t('common.evals')}</title>
</svelte:head>

{#snippet items(row: Row)}
	{@const entries = menuEntries(row)}
	{#if entries.length > 1}
		<!-- A heading needs its group: outside one the menu doesn't render. -->
		<DropdownMenu.Group>
			<DropdownMenu.GroupHeading class="text-small font-normal text-muted-foreground">
				{t('leaderboard.selected', { n: entries.length })}
			</DropdownMenu.GroupHeading>
		</DropdownMenu.Group>
	{/if}
	{#if entries.length === 2}
		<DropdownMenu.Item onSelect={() => compare(entries[0], entries[1])} icon="git-compare-arrows">
			{t('evals.compare')}
		</DropdownMenu.Item>
	{:else if entries.length === 1}
		<DropdownMenu.Item onSelect={() => compare(row.entry, null)} icon="git-compare-arrows">
			{t('leaderboard.compareWith')}
		</DropdownMenu.Item>
		{#if leader && keyOf(leader) !== keyOf(row.entry)}
			<DropdownMenu.Item onSelect={() => compare(row.entry, leader)} icon="trophy">
				{t('leaderboard.compareWithLeader')}
			</DropdownMenu.Item>
		{/if}
	{/if}
	{@const added = entries.filter((e) => e.added).length}
	<DropdownMenu.Separator />
	{#if added}
		<DropdownMenu.Item variant="destructive" onSelect={() => void remove(entries)} icon="x">
			{t('leaderboard.removeFrom', { n: added, board: named?.name ?? null })}
		</DropdownMenu.Item>
	{:else}
		<DropdownMenu.Item disabled icon="file-cog">{t('leaderboard.namedByConfig')}</DropdownMenu.Item>
	{/if}
{/snippet}

{#snippet name(row: Row)}
	{@const e = row.entry}
	{@const label = trainingLabel(e)}
	<span class={['flex min-w-0 items-center gap-2', row.sub && 'pl-6']}>
		{#if !row.sub}
			<Checkbox
				checked={selected.has(row.key)}
				onCheckedChange={() =>
					selected.has(row.key) ? selected.delete(row.key) : selected.add(row.key)}
				aria-label={t('evals.select', { name: modelName(e) })}
			/>
		{/if}
		<!-- A model's older runs open under it (E27): a chevron only where there are some. -->
		{#if !row.sub && row.model.older.length}
			{@const older = expanded.has(row.key)
				? t('leaderboard.hideOlder', { n: row.model.older.length })
				: t('leaderboard.showOlder', { n: row.model.older.length })}
			<Button
				variant="quiet"
				size="icon-xs"
				icon="chevron-right"
				class="-mx-1 size-5 aria-expanded:[&_svg]:rotate-90"
				aria-expanded={expanded.has(row.key)}
				aria-label={older}
				{@attach hint(older)}
				onclick={() => (expanded.has(row.key) ? expanded.delete(row.key) : expanded.add(row.key))}
			/>
		{/if}
		<a
			class="min-w-0 truncate underline-offset-3 hover:text-link hover:underline"
			href={runHref(org, e.project, e.run)}
			data-sveltekit-preload-data="tap"
			{@attach hint(
				`${e.name}${label ? ` ${label.text}` : ''}\n${e.project}/${e.run} · ${relativeTime(e.created_at, now)}`
			)}>{row.sub ? relativeTime(e.created_at, now) : modelName(e)}</a
		>
		{#if label}
			<!-- The name wins the room: the label gives way first, and leaves phones to the hint. -->
			<span
				class="min-w-0 shrink-[999] truncate text-small text-muted-foreground max-sm:hidden"
				{@attach hint(label.hint)}>{label.text}</span
			>
		{/if}
		{#if row.other}
			<span
				class="inline-flex flex-none"
				{@attach hint(t('evals.otherSettingsHint', { settings: e.differs.join(', ') }))}
			>
				<Chip label={t('evals.otherSettings')} dot="var(--state-preempting)" />
			</span>
		{/if}
		{#if !row.sub}
			<span class="ml-auto flex-none">
				<DropdownMenu.Root>
					<DropdownMenu.Trigger
						variant="quiet"
						size="icon-sm"
						class={ROW_MENU_TRIGGER}
						aria-label={t('common.actionsFor', { name: modelName(e) })}
						icon="ellipsis"
					/>
					<DropdownMenu.Content align="end" class="w-56">
						{@render items(row)}
					</DropdownMenu.Content>
				</DropdownMenu.Root>
			</span>
		{/if}
	</span>
{/snippet}

{#snippet addRuns(label: string, variant: 'quiet' | 'primary')}
	<!-- The org's runs, from every project; a tick pins, another unpins (E20). -->
	<RunPicker
		side="+"
		entity={org}
		project=""
		run=""
		stay
		label={t('leaderboard.searchRunsToAdd')}
		ticked={(c) => pinnedKeys.has(`${c.project}/${c.id}`)}
		onpick={(_, project, run) =>
			void pins.set(
				org,
				[{ project, run, name: run }],
				!pinnedKeys.has(`${project}/${run}`),
				named?.name
			)}
	>
		{#snippet trigger(props)}
			<Button {...props} {variant} size="bar" icon="plus">{label}</Button>
		{/snippet}
	</RunPicker>
{/snippet}

{#snippet empty()}
	<EmptyState
		title={named ? t('leaderboard.noRunsOn', { board: named.name }) : t('leaderboard.noRunsPinned')}
		description={named ? t('leaderboard.howToJoin', { board: named.name }) : undefined}
	>
		{#snippet actions()}
			{@render addRuns(t('leaderboard.addRuns'), 'primary')}
		{/snippet}
	</EmptyState>
{/snippet}

<div class="flex min-h-0 flex-1 flex-col">
	<EvalsHeader {org} tab="leaderboard">
		{#snippet controls()}
			<!-- The org's boards (041): its own, of pinned runs, then the named ones. -->
			<DropdownMenu.Root>
				<DropdownMenu.Trigger variant="quiet" size="bar" icon="trophy">
					{named?.name ?? t('leaderboard.allRuns')}
				</DropdownMenu.Trigger>
				<DropdownMenu.Content align="end" class="w-64">
					<DropdownMenu.Item
						onSelect={() => void goto(evalsHref(org))}
						icon={named ? undefined : 'check'}
					>
						{t('leaderboard.allRuns')}
					</DropdownMenu.Item>
					{#each board.boards as b (b.name)}
						<DropdownMenu.Item
							onSelect={() => void goto(evalsHref(org, b.name))}
							icon={named?.name === b.name ? 'check' : undefined}
						>
							<span class="min-w-0 flex-1 truncate">{b.name}</span>
							<!-- Its column, unless the board is named for it (decide, not "decide decide"). -->
							{#if b.key !== b.name}
								<span class="flex-none text-small text-muted-foreground">{b.key}</span>
							{/if}
						</DropdownMenu.Item>
					{/each}
					<DropdownMenu.Separator />
					<DropdownMenu.Item onSelect={() => (creating = true)} icon="plus">
						{t('leaderboard.newMore')}
					</DropdownMenu.Item>
					{#if named}
						<DropdownMenu.Item onSelect={() => (editing = true)} icon="pencil">
							{t('leaderboard.editMore', { name: named.name })}
						</DropdownMenu.Item>
						<DropdownMenu.Item
							variant="destructive"
							onSelect={() => (deleting = true)}
							icon="trash"
						>
							{t('leaderboard.delete', { name: named.name })}
						</DropdownMenu.Item>
					{/if}
				</DropdownMenu.Content>
			</DropdownMenu.Root>
			{#if !named && data.groups.length}
				<Button
					variant={allColumns ? 'quiet-on' : 'quiet'}
					size="bar"
					onclick={() => (allColumns = !allColumns)}
					{@attach hint(t('leaderboard.allColumnsHint'))}>{t('leaderboard.allColumns')}</Button
				>
			{/if}
			{#if board.other_settings.length && !overview}
				<Button
					variant={showOther ? 'quiet-on' : 'quiet'}
					size="bar"
					onclick={() => (showOther = !showOther)}
					{@attach hint(t('leaderboard.otherHint'))}
					>{showOther
						? t('leaderboard.hideOther', { n: board.other_settings.length })
						: t('leaderboard.showOther', { n: board.other_settings.length })}</Button
				>
			{/if}
			{#if board.rows.length || board.other_settings.length}
				{@render addRuns(t('leaderboard.addRuns'), 'quiet')}
				<!-- A named board's columns are its suite's; the org's own are the shared headline. -->
				{#if !named && !overview}
					<HeadlineMenu {org} {board} />
				{/if}
			{/if}
		{/snippet}
	</EvalsHeader>
	<!-- The org's own page opens on its boards at a glance, each a row of short tables by domain,
	     then every run the same way; the long table of all columns is a click away. -->
	{#if overview}
		<main class="grid min-h-0 flex-1 content-start gap-16 overflow-y-auto px-5 pt-6 pb-18">
			{#each data.groups as group (group.board?.name)}
				{@const its = group.board!}
				<section class="grid gap-6">
					<h2 class="flex items-baseline gap-2 text-body font-medium">
						<a class="hover:underline" href={evalsHref(org, its.name)}>{its.name}</a>
						<span class="text-small font-normal text-muted-foreground">
							{t('leaderboard.orderedBy', {
								suite: its.suite === its.name ? null : its.suite,
								by: group.ordered_by
							})}
						</span>
					</h2>
					<BoardGrid board={group} suite={its.suite} key={group.ordered_by} />
				</section>
			{/each}
			<section class="grid gap-6">
				<h2 class="flex items-baseline gap-2 text-body font-medium">
					{t('leaderboard.allRuns')}
					<span class="text-small font-normal text-muted-foreground"
						>{t('leaderboard.orderedBy', { suite: null, by: null })}</span
					>
				</h2>
				<BoardGrid {board} suite="report" key={null} />
			</section>
		</main>
	{:else}
		<main class="relative min-h-0 flex-1">
			<SuiteTable
				{table}
				{shown}
				{rows}
				{open}
				{sort}
				onsort={sortBy}
				nameHeader={t('evals.model')}
				meanCaption={t('leaderboard.columnCount', { n: board.mean_over.length })}
				meanHelp={t('leaderboard.meanOfColumns', { columns: board.mean_over.join(', ') })}
				{name}
				{onrowmenu}
				{empty}
			/>
		</main>
	{/if}
</div>

<BoardDialog bind:open={creating} {org} {board} />
{#if named}
	<BoardDialog bind:open={editing} {org} {board} edit />
	<ConfirmDialog
		bind:open={deleting}
		title={t('leaderboard.deleteTitle', { name: named.name })}
		description={t('leaderboard.deleteHelp')}
		confirmLabel={t('common.delete')}
		danger
		onconfirm={() => deleteBoard(named.name)}
	/>
{/if}

{#if menuAt}
	<DropdownMenu.Root bind:open={menuOpen}>
		<DropdownMenu.Trigger
			class="pointer-events-none fixed size-px opacity-0"
			style="left: {menuAt.x}px; top: {menuAt.y}px"
			tabindex={-1}
			aria-label={t('common.actionsFor', { name: modelName(menuAt.row.entry) })}
		/>
		<DropdownMenu.Content align="start" sideOffset={2} class="w-56">
			{@render items(menuAt.row)}
		</DropdownMenu.Content>
	</DropdownMenu.Root>
{/if}
