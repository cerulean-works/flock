<script lang="ts">
	import { ORDER, pagePalette } from '#lib/palette/context.svelte.ts';
	import {
		Button,
		Icon,
		Picker,
		Popover,
		Sidebar as UiSidebar,
		SidebarToggle,
		cn,
		getSidebar,
		hint,
		toast
	} from '@cerulean-works/ui';
	import { untrack } from 'svelte';
	import { invalidate } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import LogoMark from '#lib/components/LogoMark.svelte';
	import ProjectDialog from '#lib/components/ProjectDialog.svelte';
	import ProjectMenu from '#lib/components/ProjectMenu.svelte';
	import GroupMenu from '#lib/components/groups/GroupMenu.svelte';
	import { datasetsHref } from '#lib/datasets.ts';
	import {
		GROUPS,
		GroupsError,
		fromFlockFilter,
		groupHref,
		groupsApi,
		groupsCall,
		groupsHref,
		newGroupHref,
		ungroupedHref,
		type GroupList,
		type Suggestion
	} from '#lib/groups.ts';
	import { t } from '#lib/i18n/index.ts';
	import { modelsHref } from '#lib/models.ts';
	import FolderPinIcon from '#lib/components/shell/FolderPinIcon.svelte';
	import { pinnedAt, pinnedFirst, setPinned } from '#lib/project-pins.svelte.ts';
	import type { Access, OrgEntry, ProjectInfo } from '#lib/types.ts';
	import { entityHref, loginHref, projectHref } from '#lib/workspace/url.ts';
	import OrgMark from './OrgMark.svelte';
	import SettingsNav from './SettingsNav.svelte';
	import WorkspaceSwitcher from './WorkspaceSwitcher.svelte';

	interface Props {
		/** The organization in view, by ID. */
		org: string | null;
		orgs: OrgEntry[];
		projects: ProjectInfo[];
		/**
		 * What the viewer may do in the org. From outside it (`public`), the sidebar shows the org
		 * itself at the top, its public projects, and none of its members' pages (D116).
		 */
		access?: Access;
		/** The org as outsiders see it: what it's called, and its picture. */
		orgName?: string | null;
		orgAvatar?: string | null;
		/** Someone is signed in: without that, a Sign in button stands for the account menu. */
		signedIn?: boolean;
	}

	let {
		org,
		orgs,
		projects,
		access = 'member',
		orgName = null,
		orgAvatar = null,
		signedIn = true
	}: Props = $props();

	const outside = $derived(access === 'public');
	const bar = getSidebar();

	/** Inside an org (its runs, a project, its members, its datasets, models and storage), where switching
	 * orgs leaves the page. */
	const inOrg = $derived(
		!!page.route.id?.startsWith('/(app)/[entity]') ||
			!!page.route.id?.startsWith('/(app)/orgs/') ||
			!!page.route.id?.startsWith('/(app)/datasets/') ||
			!!page.route.id?.startsWith('/(app)/evals/') ||
			!!page.route.id?.startsWith('/(app)/models/') ||
			!!page.route.id?.startsWith('/(app)/storage/')
	);
	const route = $derived(page.route.id);
	/** On a settings page (account, an org's, super admin's): the settings list, Linear's way. */
	const settings = $derived(
		!!route &&
			(route.startsWith('/(app)/orgs/') ||
				route.startsWith('/(app)/account') ||
				route.startsWith('/(app)/admin'))
	);

	/**
	 * The project in view (D169): it opens in place in the Projects list, with its runs, groups,
	 * datasets and models nested under it. The sidebar never changes shape under the pointer.
	 */
	const project = $derived(
		org && page.params.project && route?.startsWith('/(app)/[entity]/[project]')
			? page.params.project
			: null
	);
	const projectRoute = '/(app)/[entity]/[project]';

	// The project's groups and suggestions (D215), from its layout's load. Suggestions arrive as a
	// promise the layout doesn't wait for: they're shown once it resolves, and a different
	// project's are cleared at once rather than shown under this one.
	let streamed = $state<{ project: string | null; list: Suggestion[] }>({
		project: null,
		list: []
	});
	$effect(() => {
		const pending = page.data.suggestions as Promise<Suggestion[]> | Suggestion[] | undefined;
		const name = project;
		if (!name) return;
		// Read without tracking: this effect writes `streamed`, and must re-run only for new data.
		if (untrack(() => streamed.project) !== name) streamed = { project: name, list: [] };
		let current = true;
		void Promise.resolve(pending ?? []).then((list) => {
			if (current) streamed = { project: name, list };
		});
		return () => {
			current = false;
		};
	});
	const groupList = $derived(
		project ? ((page.data.groups as GroupList | null | undefined) ?? null) : null
	);
	const suggestions = $derived(project && streamed.project === project ? streamed.list : []);
	const groupRoute = `${projectRoute}/groups`;
	const groupId = $derived(Number(page.params.group));

	/** Dismissing a suggestion remembers it (D219): it isn't offered again unless its runs change. */
	async function dismiss(org: string, s: Suggestion) {
		if (!project) return;
		try {
			await groupsCall(groupsApi(org, project, 'suggestions/dismiss'), {
				method: 'POST',
				body: { signature: s.signature }
			});
			await invalidate(GROUPS);
		} catch (err) {
			toast.error(err instanceof GroupsError ? err.message : t('shell.dismissFailed'));
		}
	}

	/** A suggestion opens the create page with its runs, and a W&B group's filter (D219). */
	const suggestionHref = (org: string, s: Suggestion) =>
		newGroupHref(org, project!, {
			runs: s.filter ? [] : s.runs,
			filters: (s.filter && fromFlockFilter(s.filter)) || [],
			name: s.name
		});

	const SHOWN = 12;
	let showAll = $state(false);
	// Finding a project: a picker anchored to the search icon, over the list, never pushing it.
	let searching = $state(false);
	// Pinned projects lead, in pin order, and always show; the rest by latest activity.
	const ordered = $derived(pinnedFirst(projects));

	/**
	 * Projects whose pages stay listed under them: the one in view, and those opened before it that
	 * sit above it, each with the groups it last showed. Opening a project never takes rows away
	 * above the pointer, so nothing moves under it (audit b.1 4); those below it fold.
	 */
	let kept = $state<string[]>([]);
	let seen = $state<Record<string, GroupList | null>>({});
	/** The org `kept` and `seen` belong to: another org's projects start them over. */
	let keptOrg: string | null = null;
	$effect.pre(() => {
		const name = project;
		const list = groupList;
		if (org !== keptOrg) {
			keptOrg = org;
			kept = [];
			seen = {};
		}
		if (!name) return;
		untrack(() => {
			const at = ordered.findIndex((p) => p.name === name);
			kept = [
				...kept.filter((k) => {
					const i = ordered.findIndex((p) => p.name === k);
					return k !== name && i >= 0 && i < at;
				}),
				name
			];
			seen = { ...seen, [name]: list };
		});
	});
	const pinnedCount = $derived(ordered.filter((p) => pinnedAt(p) != null).length);
	const shown = $derived(showAll ? ordered : ordered.slice(0, Math.max(SHOWN, pinnedCount)));

	let creating = $state(false);
	// New project… in ⌘K too, where the + is (members only).
	const palette = pagePalette();
	$effect(() => {
		if (!org || outside) return;
		return palette.source({
			id: 'new-project',
			order: ORDER.page,
			items: () => [
				{
					id: 'new-project',
					label: t('palette.newProject'),
					group: t('palette.thisPage'),
					keywords: ['create', 'add', 'new', 'project'],
					icon: 'plus',
					run: () => (creating = true)
				}
			]
		});
	});

	// Every row is 28px of 13px text, led by a 24px slot with its 16px icon centred, so icons and
	// labels each start on one edge. Nested rows step in by one slot, under their parent's label.
	const ITEM =
		'flex h-7 items-center gap-2 rounded-md px-1 text-body text-sidebar-foreground hover:bg-sidebar-accent aria-[current=page]:bg-sidebar-accent aria-[current=page]:font-medium [&_svg]:size-4 [&_svg]:flex-none [&_svg]:stroke-[1.75] [&_svg]:text-muted-foreground [&>svg]:mx-1';
	// A group's color square (or Ungrouped's hollow one) in the same 24px slot.
	const SQUARE = 'mx-2 size-2 flex-none rounded-xs';
	// The muted count, or live mark, at a row's right end: 24px wide, where its menu shows on hover.
	const END =
		'grid h-6 min-w-6 flex-none place-items-center px-1 text-small font-normal text-muted-foreground tabular-nums';

	let suggesting = $state(false);
</script>

<!-- The project open in the list: its runs, groups, datasets and models, one step in. -->
{#snippet projectPages(org: string, project: string)}
	{@const scope = { org, project }}
	<!-- A kept project's rows stay as they were; only the one in view is marked. -->
	{@const here = project === page.params.project}
	{@const list = here ? groupList : seen[project]}
	<div
		class="ml-6 grid gap-px py-px"
		role="group"
		aria-label={t('shell.projectNamed', { project })}
	>
		<a
			class={ITEM}
			href={projectHref(org, project)}
			aria-current={here && (route === projectRoute || route?.startsWith(`${projectRoute}/runs`))
				? 'page'
				: undefined}
		>
			<Icon name="activity" />
			{t('common.runs')}
		</a>
		{#if list}
			<!-- Groups and its children, always expanded (D215). -->
			<div class="group/groups relative">
				<a
					class={ITEM}
					href={groupsHref(org, project)}
					aria-current={here && route === groupRoute ? 'page' : undefined}
				>
					<Icon name="layers" />
					<span class="min-w-0 flex-1 truncate">{t('common.groups')}</span>
				</a>
				{#if !outside}
					<Button
						variant="ghost"
						size="icon-xs"
						class="absolute top-0.5 right-0.5 text-muted-foreground opacity-0 group-focus-within/groups:opacity-100 group-hover/groups:opacity-100 hover:bg-background/60"
						href={newGroupHref(org, project)}
						aria-label={t('shell.newGroup')}
						aria-current={here && route === `${groupRoute}/new` ? 'page' : undefined}
						icon="plus"
					/>
				{/if}
			</div>
			<ul class="ml-6 grid grid-cols-1 gap-px">
				{#each list.groups as g (g.id)}
					<!-- The group's menu shows over the count while hovered, focused or open. -->
					<li class="group/grp relative">
						<a
							class={ITEM}
							href={groupHref(org, project, g.id)}
							aria-current={here && route?.startsWith(`${groupRoute}/[group]`) && groupId === g.id
								? 'page'
								: undefined}
							{@attach hint(g.name)}
						>
							<span class={SQUARE} style:background={g.color} aria-hidden="true"></span>
							<span class="min-w-0 flex-1 truncate">{g.name}</span>
							{#if g.new_count > 0 && !outside}
								<span
									class="size-1.5 flex-none rounded-full bg-state-preempting"
									{@attach hint(t('shell.newMatches', { n: g.new_count }))}
								></span>
								<span class="sr-only">{t('shell.newAside', { n: g.new_count })}</span>
							{/if}
							<span
								class={[
									END,
									!outside &&
										'group-focus-within/grp:invisible group-hover/grp:invisible group-has-aria-expanded/grp:invisible'
								]}
							>
								{g.run_count}
							</span>
						</a>
						{#if !outside}
							<div class="absolute inset-y-0 right-0.5 flex items-center">
								<GroupMenu
									entity={org}
									{project}
									group={g}
									class="text-muted-foreground opacity-0 group-focus-within/grp:opacity-100 group-hover/grp:opacity-100 aria-expanded:opacity-100"
								/>
							</div>
						{/if}
					</li>
				{/each}
				<!-- Only while some runs are in no group: none left, nothing to show. -->
				{#if list.ungrouped_count > 0}
					<li>
						<a class={cn(ITEM, 'text-muted-foreground')} href={ungroupedHref(org, project)}>
							<span class={cn(SQUARE, 'border-[1.5px] border-faint')} aria-hidden="true"></span>
							<span class="min-w-0 flex-1 truncate">{t('shell.ungroupedRuns')}</span>
							<span class={END}>{list.ungrouped_count}</span>
						</a>
					</li>
				{/if}
				{#if here && !outside && suggestions.length}
					<!-- Suggestions fold into one control, opened as a list beside the sidebar. It is as
					     wide as its icon and count: a full row with nothing between them read as empty. -->
					<li>
						<Popover.Root bind:open={suggesting}>
							<Popover.Trigger
								variant="ghost"
								class={cn(
									ITEM,
									'w-fit justify-start pr-2 font-normal text-muted-foreground aria-expanded:bg-sidebar-accent'
								)}
								icon="sparkles"
								aria-label={t('shell.suggestedGroupsCount', { n: suggestions.length })}
								{@attach hint(t('shell.suggestedGroups'))}
							>
								<span class="text-small tabular-nums">{suggestions.length}</span>
							</Popover.Trigger>
							<Popover.Content side="right" align="start" class="w-72 gap-0 p-1">
								<ul class="grid gap-px" aria-label={t('shell.suggestedGroups')}>
									{#each suggestions as s (s.signature)}
										<li class="group/suggestion relative">
											<a
												class="flex min-h-8 items-center gap-2 rounded-md px-2 py-1 pr-8 text-body hover:bg-muted"
												href={suggestionHref(org, s)}
												onclick={() => (suggesting = false)}
												{@attach hint(
													s.source === 'wandb_group'
														? t('shell.fromWandbGroup')
														: t('shell.fromConfigs')
												)}
											>
												<span
													class="size-2 flex-none rounded-xs border-[1.5px] border-dashed border-faint"
													aria-hidden="true"
												></span>
												<span class="min-w-0 flex-1 truncate">{s.name}</span>
											</a>
											<Button
												variant="ghost"
												size="icon-xs"
												class="absolute top-1 right-1 text-muted-foreground opacity-0 group-focus-within/suggestion:opacity-100 group-hover/suggestion:opacity-100"
												aria-label={t('shell.dismissSuggestion', { name: s.name })}
												{@attach hint(t('shell.dismiss'))}
												onclick={() => dismiss(org, s)}
												icon="x"
											/>
										</li>
									{/each}
								</ul>
							</Popover.Content>
						</Popover.Root>
					</li>
				{/if}
			</ul>
		{/if}
		<!-- A project's datasets and models are its org's members' only (D165). -->
		{#if !outside}
			<a
				class={ITEM}
				href={datasetsHref(scope)}
				aria-current={here && route?.startsWith(`${projectRoute}/datasets`) ? 'page' : undefined}
			>
				<Icon name="database" />
				{t('common.datasets')}
			</a>
			<a
				class={ITEM}
				href={modelsHref(scope)}
				aria-current={here && route?.startsWith(`${projectRoute}/models`) ? 'page' : undefined}
			>
				<Icon name="box" />
				{t('common.models')}
			</a>
		{/if}
	</div>
{/snippet}

<!-- The app's sidebar: ui's places (Home to Storage, from the keymap) and below them the org's
     projects, or on a settings page the settings list in their place. -->
<UiSidebar path={page.url.pathname}>
	{#snippet header()}
		<!-- 44px, level with the page header. The mark sits in the rows' icon slot and the name on
		     their labels' edge. -->
		<span class="flex min-w-0 flex-1">
			<a href={resolve('/(app)')} class="flex h-7 items-center gap-2 rounded-md px-1">
				<LogoMark class="mx-1 size-4" />
				<span class="text-large font-semibold tracking-[-0.015em]">Flock</span>
			</a>
		</span>
		<SidebarToggle />
	{/snippet}
	{#if settings}
		<SettingsNav
			{org}
			{orgs}
			superadmin={!!page.data.shell?.me?.is_superadmin}
			item={ITEM}
			onjump={() => bar.chosen()}
		/>
	{:else}
		{#if outside && org}
			<div class="grid gap-px">
				<!-- The org being visited, in place of the switcher's: it isn't one of the viewer's. -->
				<a
					class={ITEM}
					href={entityHref(org)}
					aria-current={route === '/(app)/[entity]' ? 'page' : undefined}
				>
					<OrgMark
						name={orgName ?? org}
						src={orgAvatar}
						class="mx-1 size-4 rounded-xs text-micro"
					/>
					<span class="min-w-0 flex-1 truncate">{orgName ?? org}</span>
				</a>
			</div>
		{/if}
		{#if org}
			<!-- Its actions show while the section is hovered or focused, as Linear's do. -->
			<div class="group/section mt-5 flex h-7 items-center gap-0.5 pr-0.5 pl-2">
				<h2 class="flex-1 text-small font-medium text-muted-foreground">
					{outside ? t('shell.publicProjects') : t('common.projects')}
				</h2>
				<Picker
					bind:open={searching}
					value={project ?? null}
					items={ordered.map((p) => ({ value: p.name, label: p.name, icon: 'folder' as const }))}
					label={t('shell.searchProjects')}
					placeholder={t('shell.searchProjectsMore')}
					empty={t('shell.noProjectsMatch')}
					onchange={(name) => {
						if (name) void goto(projectHref(org!, name));
					}}
				>
					{#snippet trigger({ props })}
						<Button
							{...props}
							variant="ghost"
							size="icon-xs"
							icon="search"
							class={cn(
								'text-muted-foreground opacity-0 group-focus-within/section:opacity-100 group-hover/section:opacity-100 hover:bg-sidebar-accent',
								searching && 'bg-sidebar-accent opacity-100'
							)}
							aria-label={t('shell.searchProjects')}
							{@attach hint(t('shell.searchProjects'))}
						/>
					{/snippet}
				</Picker>
				{#if !outside}
					<Button
						variant="ghost"
						size="icon-xs"
						class="text-muted-foreground opacity-0 group-focus-within/section:opacity-100 group-hover/section:opacity-100 hover:bg-sidebar-accent"
						aria-label={t('shell.newProject')}
						{@attach hint(t('shell.newProject'))}
						onclick={() => (creating = true)}
						icon="plus"
					/>
				{/if}
			</div>
			<!-- One column no wider than the sidebar, so a long name truncates instead of widening every row. -->
			<ul class="grid grid-cols-1 gap-px">
				{#each shown as p (p.name)}
					{@const here = project === p.name}
					{@const pinned = pinnedAt(p) != null}
					<!-- The project's menu shows over the row's end while it's hovered, focused or open,
					     in place of its live count. -->
					<li>
						<div class="group/project relative">
							<a
								class={ITEM}
								href={projectHref(org, p.name)}
								class:font-medium={here}
								{@attach hint(p.description)}
							>
								<!-- A pinned project's folder carries a star; the project in view shows open, its pages
								     nested under it. The pin button covers the icon while the row is hovered. -->
								{#if pinned}<FolderPinIcon
										class={cn(!outside && 'group-hover/project:invisible')}
									/>{:else if here}<Icon
										name="folder-open"
										class={cn(!outside && 'group-hover/project:invisible')}
									/>{:else}<Icon
										name="folder"
										class={cn(!outside && 'group-hover/project:invisible')}
									/>{/if}
								<span class="min-w-0 flex-1 truncate">{p.name}</span>
								{#if p.active_run_count}
									<span
										class={cn(
											END,
											'gap-1.5 group-focus-within/project:invisible group-hover/project:invisible',
											!outside && 'group-has-aria-expanded/project:invisible'
										)}
										{@attach hint(t('shell.running', { n: p.active_run_count }))}
									>
										<span class="flex items-center gap-1.5">
											<span class="size-1.5 rounded-full bg-state-running" aria-hidden="true"
											></span>
											{p.active_run_count}
										</span>
									</span>
									<span class="sr-only">{t('shell.runningAside', { n: p.active_run_count })}</span>
								{/if}
							</a>
							{#if !outside}
								<Button
									variant="ghost"
									size="icon-xs"
									class="absolute inset-y-0 left-1 my-auto text-muted-foreground opacity-0 group-hover/project:opacity-100 hover:bg-transparent hover:text-foreground focus-visible:opacity-100 [&_svg]:size-4 [&_svg]:stroke-[1.75]"
									aria-label={t(pinned ? 'shell.unpinNamed' : 'shell.pinNamed', { name: p.name })}
									aria-pressed={pinned}
									{@attach hint(pinned ? t('shell.unpin') : t('shell.pinToTop'))}
									onclick={() => setPinned(org, p.name, !pinned)}
								>
									<FolderPinIcon filled={pinned} />
								</Button>
								<div class="absolute inset-y-0 right-0.5 flex items-center">
									<ProjectMenu
										entity={org}
										project={p}
										from={here ? 'project' : 'list'}
										class="text-muted-foreground opacity-0 group-focus-within/project:opacity-100 group-hover/project:opacity-100 aria-expanded:opacity-100"
									/>
								</div>
							{/if}
						</div>
						<!-- The one in view from the first paint (the server's too); the kept ones once opened. -->
						{#if p.name === project || kept.includes(p.name)}{@render projectPages(
								org,
								p.name
							)}{/if}
					</li>
				{:else}
					<li class="px-2 py-1 text-body text-muted-foreground">
						{outside ? t('shell.noPublicProjects') : t('shell.noProjects')}
					</li>
				{/each}
			</ul>
			{#if ordered.length > shown.length}
				<Button
					variant="quiet"
					size="sm"
					class="mt-1 text-muted-foreground"
					onclick={() => (showAll = true)}
				>
					{t('shell.showMore', { n: ordered.length - shown.length })}
				</Button>
			{/if}
			{#if project && !shown.some((p) => p.name === project) && (!page.error || projects.some((p) => p.name === project))}
				<!-- A project beyond the shown ones (or outside the org's list): still open in place.
				     Not one whose address failed and the org doesn't list: it doesn't exist. -->
				<div class="mt-1 grid grid-cols-1 gap-px">
					<a
						class={ITEM}
						href={projectHref(org, project)}
						aria-current={route === projectRoute ? 'page' : undefined}
					>
						<Icon name="folder-open" />
						<span class="min-w-0 flex-1 truncate">{project}</span>
					</a>
					{@render projectPages(org, project)}
				</div>
			{/if}
		{/if}
	{/if}
	{#snippet footer()}
		{#if signedIn}
			<!-- The org and who is signed in. From outside the org, it names only the viewer's own. -->
			<WorkspaceSwitcher org={outside ? null : org} {orgs} stay={!inOrg} />
		{:else}
			<Button
				variant="outline"
				class="w-full"
				href={loginHref(page.url)}
				data-sveltekit-reload
				icon="log-in"
			>
				{t('shell.signIn')}
			</Button>
		{/if}
	{/snippet}
</UiSidebar>

{#if org && !outside}<ProjectDialog bind:open={creating} entity={org} />{/if}
