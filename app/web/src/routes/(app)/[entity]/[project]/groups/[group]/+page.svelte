<script lang="ts">
	import { Button, DropdownMenu, EmptyState, StateMark, hint, toast } from '@cerulean-works/ui';
	import { untrack } from 'svelte';
	import { goto, invalidate, refreshAll } from '$app/navigation';
	import { page } from '$app/state';
	import type { ResolvedPathname } from '$app/types';
	import { bestRows, chartStyle } from '#lib/chart/grouping.ts';
	import { runValues } from '#lib/data/run-values.svelte.ts';
	import { evalTable } from '#lib/eval-table.ts';
	import { evalRuns } from '#lib/evals-view.svelte.ts';
	import RunView from '#lib/components/RunView.svelte';
	import type { DisplaySetting } from '#lib/components/ViewSettings.svelte';
	import DeleteGroupDialog from '#lib/components/groups/DeleteGroupDialog.svelte';
	import { clearRunPages } from '#lib/data/cache.ts';
	import type { ProjectEvent } from '#lib/data/live.ts';
	import {
		GROUPS,
		GroupsError,
		classifyColumns,
		displayKey,
		editGroupHref,
		fromFlockFilter,
		groupHref,
		groupsApi,
		groupsCall,
		groupsHref,
		keysOf,
		valueKey,
		viewOf,
		type BestOrder,
		type GroupView,
		type Kind
	} from '#lib/groups.ts';
	import { appearance } from '#lib/appearance.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { describeFilters } from '#lib/workspace/filters.ts';
	import { entityHref } from '#lib/workspace/url.ts';
	import { Workspace, setWorkspace } from '#lib/workspace/workspace.svelte.ts';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const entity = $derived(page.params.entity!);
	const project = $derived(page.params.project!);
	/** Outside the org: read-only, nothing saved (D116). */
	const readonly = $derived(data.shell.access === 'public');
	const group = $derived(data.group);

	// ------------------------------------------------------------------------------------------
	// Columns (D218): the API's kinds, or the same rules here when it couldn't say.

	const kinds = $derived.by((): Record<string, Kind> => {
		const out: Record<string, Kind> = data.columns
			? Object.fromEntries(data.columns.map((c) => [c.key, c.kind]))
			: classifyColumns(configs(), group.columns);
		if (group.repeat_key) out[group.repeat_key] = 'repeat';
		return out;
	});
	const varies = $derived(keysOf(kinds, 'varies'));
	/** Each key's number of distinct values, when the API said. */
	const distinct = $derived(
		Object.fromEntries((data.columns ?? []).map((c) => [c.key, c.distinct]))
	);
	const repeatKeys = $derived(keysOf(kinds, 'repeat'));
	const repeatKey = $derived(group.repeat_key ?? repeatKeys[0] ?? null);

	const bestKey = $derived(group.best_key ?? data.groups?.best_key ?? null);
	const bestOrder = $derived<BestOrder | null>(group.best_order ?? data.groups?.best_order ?? null);

	// ------------------------------------------------------------------------------------------
	// The runs, with the Runs page's table and charts (D222): the group's members only.

	/** Its settings as saved, or as just picked while the save is on its way. */
	let viewOverride = $state<GroupView | null>(null);
	const view = $derived<GroupView>(
		viewOverride ?? viewOf(group.view, varies, distinct, keysOf(kinds, 'repeat'))
	);
	/** What each run's configuration is: every varying value but its seed's. */
	const configOf = $derived.by(() => {
		const keys = varies.filter((k) => k !== repeatKey);
		return data.runs.runs.map((_, row) => keys.map((k) => valueKey(ws.cell(row, k))).join('|'));
	});
	/** Whether some of the page's runs repeat a configuration with another seed. */
	const repeats = $derived(repeatKey != null && new Set(configOf).size < configOf.length);
	/** Repeats are drawn as one mean line, unless each run is asked for. */
	const averaged = $derived(repeats && view.seeds !== 'runs');
	/** Only each group's best run (or best configuration's mean) is charted. */
	const showBest = $derived(view.show === 'best' && bestKey != null && bestOrder != null);

	const ws: Workspace = new Workspace(
		() => data.meta,
		() => data.runs,
		() => data.people,
		{
			group: () => data.group.id,
			href: (params) => {
				const qs = params.toString();
				const base = groupHref(entity, project, data.group.id);
				return `${base}${qs ? `?${qs}` : ''}` as ResolvedPathname;
			},
			style: () => {
				const by = view.split;
				const color = view.color;
				const style = chartStyle(
					ws.page.runs.map((r, row) => ({
						name: r.name,
						group: by ? ws.cell(row, by) : undefined,
						color: color ? ws.cell(row, color) : undefined,
						config: averaged ? configOf[row] : null
					})),
					{
						groupBy: by && displayKey(by),
						colorBy: color && displayKey(color),
						band: view.seeds === 'minmax' ? 'minmax' : 'std',
						dark: appearance.dark,
						domain: domainOf(by, color)
					}
				);
				if (!showBest || !bestKey || !bestOrder) return style;
				const only = bestRows(
					ws.page.runs.map((_, row) => ({
						group: by ? ws.cell(row, by) : undefined,
						config: averaged ? configOf[row] : null,
						value: ws.cell(row, bestKey)
					})),
					bestOrder
				);
				return { ...(style ?? { colors: null, means: [], band: 'std', legend: [] }), only };
			}
		}
	);
	setWorkspace(ws);

	/**
	 * Every value the Group by and Color by keys take in the whole group, so a run keeps its
	 * color while a search or filter shows only some (the values route, read once per visit).
	 */
	function domainOf(by: string | null | undefined, color: string | null | undefined) {
		const keys = [by, color].filter((k): k is string => !!k);
		if (!keys.length) return undefined;
		const all = runValues(entity, project, keys, data.group.id);
		const values = (k: string | null | undefined) => (k ? all[k]?.map((v) => v.value) : undefined);
		return { group: values(by), color: values(color) };
	}

	/**
	 * A group of eval runs (some run has a suite score; the columns are the project's) opens on
	 * the Evals preset of the table, its runs ranked by suites, as on the Runs page.
	 */
	const evalGroup = $derived(evalTable(evalRuns(ws)).rows.length > 0);

	/** The page's runs' configs, for the kind rules when the API couldn't say. */
	function configs() {
		const keys = data.meta.columns.filter((c) => c.key.startsWith('config.')).map((c) => c.key);
		return data.runs.runs.map((_, row) =>
			Object.fromEntries(keys.map((k) => [k, ws.cell(row, k)]).filter(([, v]) => v != null))
		);
	}

	// The viewer's panel arrangement for this group, once hydrated (the server can't know it).
	$effect(() => {
		void [ws.meta.entity, ws.meta.project, data.group.id];
		untrack(() => ws.restoreLayout());
	});

	// ------------------------------------------------------------------------------------------
	// The table's primary columns: what the assistant reads as this group's (streamed), else its
	// Varies columns; with the best-by column after them.

	let primaryKeys = $state<string[] | null>(null);
	$effect(() => {
		const pending = data.primary;
		primaryKeys = null;
		let current = true;
		void pending.then((keys) => {
			if (current) primaryKeys = keys;
		});
		return () => (current = false);
	});
	const primary = $derived.by(() => {
		const known = new Set(ws.meta.columns.map((c) => c.key));
		const asColumn = (k: string) =>
			known.has(k) ? k : known.has(`config.${k}`) ? `config.${k}` : k;
		const keys = (primaryKeys?.length ? primaryKeys : varies).map(asColumn);
		const all = bestKey && !keys.includes(bestKey) ? [...keys, bestKey] : keys;
		// The viewer's order, as dragged and saved on the group; new suggestions follow it.
		const saved = orderOverride ?? savedOrder(group.view.suggested);
		if (!saved) return all;
		const placed = saved.filter((k) => all.includes(k));
		return [...placed, ...all.filter((k) => !placed.includes(k))];
	});

	/** The suggested columns' order last dragged, while its save is on its way. */
	let orderOverride = $state<string[] | null>(null);
	const savedOrder = (v: unknown) =>
		Array.isArray(v) && v.every((k) => typeof k === 'string') ? (v as string[]) : null;
	function onprimaryorder(keys: string[]) {
		orderOverride = keys;
		void save({ view: { ...group.view, suggested: keys } }, t('groups.couldntSaveOrder')).finally(
			() => (orderOverride = null)
		);
	}

	// ------------------------------------------------------------------------------------------
	// Settings saved on the group: its charts' view (D222) and its Best by (D217).

	/** Saves `body` on the group; `failed` is what's said when no reason comes back. */
	async function save(body: Record<string, unknown>, failed: string) {
		if (readonly) return;
		try {
			await groupsCall(groupsApi(entity, project, String(group.id)), { method: 'PATCH', body });
			await invalidate(GROUPS);
		} catch (err) {
			toast.error(err instanceof GroupsError ? err.message : failed);
		}
	}

	function setView(next: GroupView) {
		viewOverride = next;
		void save({ view: { ...group.view, ...next } }, t('groups.couldntSaveView')).finally(
			() => (viewOverride = null)
		);
	}

	const keyOptions = (keys: readonly string[]) => [
		{ value: null, label: t('groups.none') },
		...keys.map((k) => ({ value: k, label: displayKey(k) }))
	];
	const SHOW = [
		{ value: 'all', label: t('groups.showAll') },
		{ value: 'best', label: t('groups.showBestPerGroup') }
	];
	const REPEATS = [
		{ value: 'std', label: t('groups.repeatsAverage') },
		{ value: 'runs', label: t('groups.repeatsEachRun') }
	];

	/** How the runs are drawn, atop the view's settings: those that apply to this group's runs. */
	const display = $derived.by((): DisplaySetting[] => {
		const out: DisplaySetting[] = [];
		if (varies.length)
			out.push(
				{
					label: t('groups.groupBy'),
					value: view.split,
					options: keyOptions(varies),
					onchange: (split) => setView({ ...view, split }),
					title: t('groups.groupByHint'),
					mono: true
				},
				{
					label: t('groups.colorBy'),
					value: view.color,
					options: keyOptions([...varies, ...repeatKeys]),
					onchange: (color) => setView({ ...view, color }),
					title: t('groups.colorByHint'),
					mono: true
				}
			);
		if (bestKey && bestOrder)
			out.push({
				label: t('common.show'),
				value: showBest ? 'best' : 'all',
				options: SHOW,
				onchange: (show) => setView({ ...view, show: show === 'best' ? 'best' : 'all' }),
				title: view.split
					? t('groups.showHintBy', {
							metric: displayKey(bestKey),
							key: displayKey(view.split)
						})
					: t('groups.showHint', { metric: displayKey(bestKey) })
			});
		if (repeats)
			out.push({
				label: t('groups.repeats'),
				value: view.seeds === 'runs' ? 'runs' : 'std',
				options: REPEATS,
				onchange: (seeds) => setView({ ...view, seeds: seeds === 'runs' ? 'runs' : 'std' }),
				title: t('groups.repeatsHint', { key: displayKey(repeatKey) })
			});
		return out;
	});

	// ------------------------------------------------------------------------------------------
	// The header: the filter in words (D222), in its color's hover and its menu, and editing the
	// group (D223).

	const kindOf = (key: string) => ws.meta.columns.find((c) => c.key === key)?.kind;
	const groupFilters = $derived(fromFlockFilter(group.filter));
	const filterText = $derived(
		groupFilters === null
			? JSON.stringify(group.filter)
			: groupFilters.length
				? describeFilters(groupFilters, kindOf, false, ws.people)
				: null
	);
	/** What the group holds, in words: under its color's hover and atop its menu. */
	const about = $derived(
		filterText
			? t('groups.aboutFilter', { filter: filterText, n: group.run_count })
			: t('groups.aboutByHand', { n: group.run_count })
	);

	/** The "Delete group…" confirmation is open. */
	let deleting = $state(false);
	/** The edit page (D223); with its new matches first (D216). */
	const editHref = (fresh = false) => editGroupHref(entity, project, group.id, fresh);

	// ------------------------------------------------------------------------------------------
	// Live updates (D228): the project renamed, deleted or made private.

	function onproject(e: ProjectEvent) {
		if (e.visibility === 'private') {
			toast(t('groups.notPublic', { project }), { id: 'project' });
			clearRunPages();
			void refreshAll();
		} else if (e.deleted) {
			toast(t('groups.projectDeleted', { project }), { id: 'project' });
			void goto(entityHref(entity), { replaceState: true });
		} else {
			const to = e.renamed_to ?? project;
			toast(t('groups.projectRenamed', { name: to }), { id: 'project' });
			clearRunPages();
			void goto(groupsHref(entity, to), { replaceState: true });
		}
	}
</script>

<svelte:head>
	<title>{group.name} · {project} · {data.shell.orgName ?? entity}</title>
</svelte:head>

<RunView
	chartUI={data.chartUI}
	title={group.name}
	initialView={evalGroup ? 'table' : 'visualize'}
	evalPreset
	evalsFirst={evalGroup}
	{primary}
	{onprimaryorder}
	{onproject}
	{readonly}
	nameW={data.shell.nameW}
	tableW={data.shell.tableW}
	stacked={data.shell.stacked}
	tableH={data.shell.tableH}
	best={{
		key: bestKey,
		order: bestOrder,
		source: group.best_key ? t('groups.ownSetting') : t('groups.projectSetting'),
		onchange: (key, o) => void save({ best_key: key, best_order: o }, t('groups.couldntSaveBest')),
		disabled: readonly
	}}
	{display}
>
	{#snippet leading()}
		<!-- A 12px swatch: an icon's weight, not a block beside the title. -->
		<span class="size-3 rounded-[3px]" style:background={group.color} {@attach hint(about)}></span>
	{/snippet}
	{#snippet badges()}
		{#if !readonly}
			<DropdownMenu.Root>
				<DropdownMenu.Trigger
					variant="ghost"
					size="icon-sm"
					icon="ellipsis"
					class="relative text-muted-foreground"
					aria-label={group.new_count > 0
						? t('groups.groupActionsNew', { n: group.new_count })
						: t('groups.groupActions')}
					{@attach hint(t('groups.groupActions'))}
				>
					{#if group.new_count > 0}
						<span
							class="absolute top-0.5 right-0.5 size-1.5 rounded-full bg-state-preempting"
							aria-hidden="true"
						></span>
					{/if}
				</DropdownMenu.Trigger>
				<DropdownMenu.Content align="start" class="w-72">
					<!-- A heading needs its group: outside one the menu doesn't render. -->
					<DropdownMenu.Group>
						<DropdownMenu.GroupHeading class="font-normal text-muted-foreground"
							>{about}</DropdownMenu.GroupHeading
						>
					</DropdownMenu.Group>
					<DropdownMenu.Separator />
					<DropdownMenu.Item href={editHref()} icon="pencil"
						>{t('groups.editGroup')}</DropdownMenu.Item
					>
					{#if group.new_count > 0}
						<DropdownMenu.Item href={editHref(true)}>
							<span class="mx-[3px] size-[7px] rounded-full bg-state-preempting"></span>
							{t('groups.reviewNew', { n: group.new_count })}
						</DropdownMenu.Item>
					{/if}
					<DropdownMenu.Separator />
					<DropdownMenu.Item variant="destructive" onSelect={() => (deleting = true)} icon="trash">
						{t('groups.deleteGroupMore')}
					</DropdownMenu.Item>
				</DropdownMenu.Content>
			</DropdownMenu.Root>
		{/if}
	{/snippet}
	{#snippet actions()}
		<!-- The live stream says nothing while it's connected: only a lost connection is news. -->
		{#if ws.connection === 'offline'}
			<span class="connection flex" role="status">
				<StateMark
					state="preempting"
					label={t('groups.reconnecting')}
					class="text-muted-foreground"
				/>
			</span>
		{/if}
	{/snippet}
	{#snippet empty()}
		<EmptyState
			class="empty absolute inset-0 z-4 overflow-y-auto bg-background"
			title={t('groups.noRunsInGroup')}
			description={t('groups.noRunsInGroupAbout')}
		>
			{#snippet actions()}
				{#if !readonly}
					<Button variant="outline" href={editHref()}>{t('groups.editGroup')}</Button>
				{/if}
			{/snippet}
		</EmptyState>
	{/snippet}
</RunView>

{#if !readonly}
	<DeleteGroupDialog bind:open={deleting} {entity} {project} {group} />
{/if}
