<script lang="ts">
	import { hint } from '#lib/hint.svelte.ts';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import EllipsisIcon from '@lucide/svelte/icons/ellipsis';
	import GitCompareArrowsIcon from '@lucide/svelte/icons/git-compare-arrows';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import TrophyIcon from '@lucide/svelte/icons/trophy';
	import XIcon from '@lucide/svelte/icons/x';
	import { SvelteSet } from 'svelte/reactivity';
	import { goto } from '$app/navigation';
	import Page from '#lib/components/Page.svelte';
	import EmptyState from '#lib/components/EmptyState.svelte';
	import SuiteTable, { type SuiteRow } from '#lib/components/SuiteTable.svelte';
	import EvalsHeader from '#lib/components/evals/EvalsHeader.svelte';
	import HeadlineMenu from '#lib/components/evals/HeadlineMenu.svelte';
	import RunPicker from '#lib/components/run/RunPicker.svelte';
	import { ROW_MENU_TRIGGER } from '#lib/components/RowMenu.svelte';
	import { Badge } from '#lib/components/ui/badge/index.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Checkbox } from '#lib/components/ui/checkbox/index.js';
	import * as DropdownMenu from '#lib/components/ui/dropdown-menu/index.js';
	import { shownSuites, sortSuiteRows, type SuiteSort } from '#lib/eval-table.ts';
	import {
		evalsCompareHref,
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

	// Flock orders the rows by mean rank (best first); a header sorts them here.
	let sort = $state<SuiteSort>({ key: 'mean', best: true });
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

	/** The best model by mean rank, which Compare with leader pairs a row with. */
	const leader = $derived(board.rows.find((r) => r.mean_rank !== null) ?? null);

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

	const remove = (entries: BoardEntry[]) => {
		for (const e of entries) selected.delete(keyOf(e));
		return pins.set(
			org,
			entries.map((e) => ({ project: e.project, run: e.run, name: modelName(e) })),
			false
		);
	};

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
		new Set([...board.rows, ...board.other_settings].flatMap((r) => [r, ...r.older]).map(keyOf))
	);
	const meanOver = $derived(board.mean_over.length);
</script>

<svelte:head>
	<title>Leaderboard · Evals</title>
</svelte:head>

{#snippet items(row: Row)}
	{@const entries = menuEntries(row)}
	{#if entries.length > 1}
		<DropdownMenu.Label class="text-xs font-normal text-muted-foreground">
			{entries.length} selected
		</DropdownMenu.Label>
	{/if}
	{#if entries.length === 2}
		<DropdownMenu.Item onSelect={() => compare(entries[0], entries[1])}>
			<GitCompareArrowsIcon /> Compare
		</DropdownMenu.Item>
	{:else if entries.length === 1}
		<DropdownMenu.Item onSelect={() => compare(row.entry, null)}>
			<GitCompareArrowsIcon /> Compare with…
		</DropdownMenu.Item>
		{#if leader && keyOf(leader) !== keyOf(row.entry)}
			<DropdownMenu.Item onSelect={() => compare(row.entry, leader)}>
				<TrophyIcon /> Compare with leader
			</DropdownMenu.Item>
		{/if}
	{/if}
	<DropdownMenu.Separator />
	<DropdownMenu.Item variant="destructive" onSelect={() => void remove(entries)}>
		<XIcon />
		{entries.length > 1 ? `Remove ${entries.length} from leaderboard` : 'Remove from leaderboard'}
	</DropdownMenu.Item>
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
				aria-label="Select {modelName(e)}"
			/>
		{/if}
		<!-- A model's older runs open under it (E27): a chevron only where there are some. -->
		{#if !row.sub && row.model.older.length}
			<button
				type="button"
				class="-mx-1 grid size-5 flex-none place-items-center rounded text-muted-foreground hover:bg-muted"
				aria-expanded={expanded.has(row.key)}
				aria-label="{expanded.has(row.key) ? 'Hide' : 'Show'} {row.model.older.length} older run{row
					.model.older.length === 1
					? ''
					: 's'}"
				onclick={() => (expanded.has(row.key) ? expanded.delete(row.key) : expanded.add(row.key))}
			>
				<ChevronRightIcon class={['size-3.5', expanded.has(row.key) && 'rotate-90']} />
			</button>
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
				class="min-w-0 shrink-[999] truncate text-xs text-muted-foreground max-sm:hidden"
				{@attach hint(label.hint)}>{label.text}</span
			>
		{/if}
		{#if row.other}
			<Badge
				variant="secondary"
				class="bg-state-preempting/10 text-state-preempting"
				{@attach hint(`Scored with another ${e.differs.join(', ')} than most runs: not ranked`)}
				>Other settings</Badge
			>
		{/if}
		{#if !row.sub}
			<span class="ml-auto flex-none">
				<DropdownMenu.Root>
					<DropdownMenu.Trigger class={ROW_MENU_TRIGGER} aria-label="Actions for {modelName(e)}">
						<EllipsisIcon class="size-4" />
					</DropdownMenu.Trigger>
					<DropdownMenu.Content align="end" class="w-56">
						{@render items(row)}
					</DropdownMenu.Content>
				</DropdownMenu.Root>
			</span>
		{/if}
	</span>
{/snippet}

{#snippet addRuns(label: string, variant: 'quiet' | 'default')}
	<!-- The org's runs, from every project; a tick pins, another unpins (E20). -->
	<RunPicker
		side="+"
		entity={org}
		project=""
		run=""
		stay
		label="Search runs to add"
		ticked={(c) => pinnedKeys.has(`${c.project}/${c.id}`)}
		onpick={(_, project, run) =>
			void pins.set(org, [{ project, run, name: run }], !pinnedKeys.has(`${project}/${run}`))}
	>
		{#snippet trigger(props)}
			<Button {...props} {variant} size="bar"><PlusIcon /> {label}</Button>
		{/snippet}
	</RunPicker>
{/snippet}

{#snippet empty()}
	<EmptyState variant="onboarding" title="No runs pinned">
		{#snippet actions()}
			{@render addRuns('Add runs…', 'default')}
		{/snippet}
	</EmptyState>
{/snippet}

<Page width="full">
	<EvalsHeader {org} tab="leaderboard">
		{#snippet controls()}
			{#if board.other_settings.length}
				<Button
					variant={showOther ? 'quiet-on' : 'quiet'}
					size="bar"
					onclick={() => (showOther = !showOther)}
					{@attach hint('Eval runs scored with other settings than most: never ranked')}
					>{showOther ? 'Hide' : 'Show'} {board.other_settings.length} on other settings</Button
				>
			{/if}
			{#if board.rows.length || board.other_settings.length}
				{@render addRuns('Add runs…', 'quiet')}
				<HeadlineMenu {org} {board} />
			{/if}
		{/snippet}
	</EvalsHeader>
	<main class="relative min-h-0 flex-1">
		<SuiteTable
			{table}
			{shown}
			{rows}
			{open}
			{sort}
			onsort={sortBy}
			nameHeader="Model"
			meanCaption="{meanOver} column{meanOver === 1 ? '' : 's'}"
			meanHelp="A reading order: the mean of a model's ranks over {board.mean_over.join(', ') ||
				'no column'}, the columns eval runs are ranked in; 1 is best. In-loop rows from training runs rank beside them, scored on fewer docs. No result rests on it."
			{name}
			{onrowmenu}
			{empty}
		/>
	</main>
</Page>

{#if menuAt}
	<DropdownMenu.Root bind:open={menuOpen}>
		<DropdownMenu.Trigger
			class="pointer-events-none fixed size-px opacity-0"
			style="left: {menuAt.x}px; top: {menuAt.y}px"
			tabindex={-1}
			aria-label="Actions for {modelName(menuAt.row.entry)}"
		/>
		<DropdownMenu.Content align="start" sideOffset={2} class="w-56">
			{@render items(menuAt.row)}
		</DropdownMenu.Content>
	</DropdownMenu.Root>
{/if}
