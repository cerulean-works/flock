<script lang="ts">
	import { DropdownMenu, Swatch } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import type { Group, GroupList } from '#lib/groups.ts';
	import { openNewGroup } from '#lib/workspace/new-group.svelte.ts';
	import { addToGroup } from '#lib/workspace/run-edits.ts';
	import { menuRows, runActions } from '#lib/workspace/run-actions.ts';
	import { getWorkspace } from '#lib/workspace/workspace.svelte.ts';
	import { openMenuTrigger } from './AnchoredForm.svelte';
	import MenuSearch from './MenuSearch.svelte';
	import TagsEditor from './TagsEditor.svelte';

	/** A row's menu items: its own actions, or its selection's. */
	let { row }: { row: number } = $props();

	const ws = getWorkspace();
	const rows = $derived(menuRows(ws, row));
	const ids = $derived(rows.map((r) => ws.page.runs[r].id));
	// The project's groups, where the project has them (the sidebar reads the same list).
	const groups = $derived((page.data.groups as GroupList | null | undefined)?.groups ?? null);
	const actions = $derived(
		runActions(ws, rows, rows.length > 1).filter((a) => a.key !== 'group' || groups)
	);

	let query = $state('');
	const matches = $derived.by(() => {
		const q = query.trim().toLowerCase();
		return (groups ?? []).filter((g) => !q || g.name.toLowerCase().includes(q));
	});
	const typed = $derived(query.trim());
	const exact = $derived((groups ?? []).some((g) => g.name.toLowerCase() === typed.toLowerCase()));
	const runsText = (n: number) => (n === 1 ? ws.nameOf(rows[0]) : t('runs.nRuns', { n }));

	const addTo = (group: Group) =>
		addToGroup(ws.meta.entity, ws.meta.project, ids, group, runsText(ids.length));
</script>

{#if rows.length > 1}
	<!-- Plain text, not a group's heading: the items after it are not in a group. -->
	<div class="px-2 py-1.5 text-small text-muted-foreground">
		{t('runs.selected', { n: rows.length })}
	</div>
{/if}
{#each actions as a (a.key)}
	{#if a.destructive}<DropdownMenu.Separator />{/if}
	{#if a.key === 'tag'}
		<!-- Tags open beside the menu, which dims while they're edited. -->
		<DropdownMenu.Sub>
			<DropdownMenu.SubTrigger icon={a.icon}>{a.label}</DropdownMenu.SubTrigger>
			<DropdownMenu.SubContent class="w-72 p-0" sideOffset={6}>
				<TagsEditor {ids} />
			</DropdownMenu.SubContent>
		</DropdownMenu.Sub>
	{:else if a.key === 'group'}
		<!-- The project's groups, searchable; New group… at the foot names one for these runs. -->
		<DropdownMenu.Sub onOpenChange={(o: boolean) => o && (query = '')}>
			<DropdownMenu.SubTrigger icon={a.icon}>{a.label}</DropdownMenu.SubTrigger>
			<DropdownMenu.SubContent class="w-60 p-0" sideOffset={6}>
				{#if groups?.length}
					<!-- Enter takes the first row: the best match, or Create when nothing matches. -->
					<MenuSearch
						placeholder={t('runs.searchOrCreate')}
						label={t('runs.searchGroups')}
						bind:value={query}
						menu
						onkeydown={(e) => {
							if (e.key !== 'Enter' || !query.trim()) return;
							e.preventDefault();
							e.currentTarget
								.closest('[role=menu]')
								?.querySelector<HTMLElement>('[role=menuitem]')
								?.click();
						}}
					/>
					<div class="max-h-64 overflow-y-auto p-1">
						{#each matches as g (g.id)}
							<DropdownMenu.Item onSelect={() => void addTo(g)}>
								<Swatch color={g.color} size="md" class="mr-1.5" />
								{g.name}
							</DropdownMenu.Item>
						{/each}
						{#if typed && !exact}
							<!-- Nothing named so: make it (the form starts with the name). -->
							<DropdownMenu.Item
								onSelect={() => openNewGroup(ws, rows, openMenuTrigger(), typed)}
								icon="plus"
							>
								{t('runs.createGroup', { name: typed })}
							</DropdownMenu.Item>
						{/if}
					</div>
					<DropdownMenu.Separator class="my-0" />
				{/if}
				<div class="p-1">
					<DropdownMenu.Item onSelect={() => openNewGroup(ws, rows, openMenuTrigger())} icon="plus">
						{t('runs.newGroup')}
					</DropdownMenu.Item>
				</div>
			</DropdownMenu.SubContent>
		</DropdownMenu.Sub>
	{:else}
		<DropdownMenu.Item
			variant={a.destructive ? 'destructive' : 'default'}
			icon={a.icon}
			onSelect={() => {
				// eslint-disable-next-line svelte/no-navigation-without-resolve -- built by compareHref
				if (a.href) void goto(a.href);
				else a.run?.();
			}}
		>
			{a.label}
		</DropdownMenu.Item>
	{/if}
{/each}
