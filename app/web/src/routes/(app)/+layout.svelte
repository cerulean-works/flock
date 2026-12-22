<script lang="ts">
	import {
		Button,
		CommandPalette,
		KeyboardLayer,
		Keymap,
		PaletteController,
		Sheet,
		ShortcutSheet,
		hint,
		setKeymap,
		setPalette
	} from '@cerulean-works/ui';
	import { tick } from 'svelte';
	import SidebarToggleIcon from '#lib/components/shell/SidebarToggleIcon.svelte';
	import { afterNavigate, beforeNavigate, goto } from '$app/navigation';
	import { openingCurveUrl, preloadRunCurves } from '#lib/data/run-navigation.ts';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import LogoMark from '#lib/components/LogoMark.svelte';
	import ResizeHandle from '#lib/components/ResizeHandle.svelte';
	import OrgMark from '#lib/components/shell/OrgMark.svelte';
	import Sidebar from '#lib/components/shell/Sidebar.svelte';
	import WorkspaceSwitcher from '#lib/components/shell/WorkspaceSwitcher.svelte';
	import { datasetsHref } from '#lib/datasets.ts';
	import { groupsHref } from '#lib/groups.ts';
	import { SHORTCUTS, hintWithKeys, places, shortcut } from '#lib/keys/registry.ts';
	import { modelsHref } from '#lib/models.ts';
	import { homeField, preloadPlace } from '#lib/palette/context.svelte.ts';
	import { shellSources } from '#lib/palette/shell.svelte.ts';
	import { warm } from '#lib/palette/warm.svelte.ts';
	import { recent, visitKind } from '#lib/recent.svelte.ts';
	import { entityHref, loginHref } from '#lib/workspace/url.ts';
	import { storageHref } from '#lib/storage.ts';
	import { SIDEBAR_W, saveWidth } from '#lib/widths.ts';
	import type { LayoutProps } from './$types';

	let { data, children }: LayoutProps = $props();

	// Wide windows show the sidebar beside the page, or a rail once it's hidden; narrow ones a
	// top bar that opens it as a drawer. Pages have no header of their own.
	let collapsed = $derived(data.shell.collapsed);
	let sidebarW = $derived(data.shell.sidebarW);
	let drawer = $state(false);

	async function setCollapsed(value: boolean) {
		collapsed = value;
		document.cookie = `flock_sidebar=${value ? 'collapsed' : 'open'}; path=/; max-age=31536000; samesite=lax`;
		// Focus left with the control that was removed: onto the one that undoes it.
		await tick();
		if (!document.activeElement || document.activeElement === document.body)
			document
				.querySelector<HTMLElement>(`[aria-label="${value ? 'Show sidebar' : 'Hide sidebar'}"]`)
				?.focus();
	}

	beforeNavigate(({ from, to, complete }) => {
		if (
			to?.route.id !== '/(app)/[entity]/[project]/runs/[run]' ||
			from?.url.pathname === to.url.pathname
		)
			return;
		const { entity, project, run } = to.params ?? {};
		if (entity && project && run) preloadRunCurves(openingCurveUrl(entity, project, run), complete);
	});
	afterNavigate(() => (drawer = false));

	const signedIn = $derived(!!data.shell.me);
	// From outside the org: none of its members' pages, and the org itself in the sidebar.
	const outside = $derived(data.shell.access === 'public');

	// The keys and the palette (signed in only: without it nothing below draws or answers them).
	// The keymap is every place and shortcut, declared once in the registry; pages add their own
	// rows and shortcuts while they show.
	const keymap = setKeymap(
		new Keymap({
			// eslint-disable-next-line svelte/no-navigation-without-resolve -- built with resolve()
			navigate: (href) => void goto(href),
			shortcuts: SHORTCUTS
		})
	);
	// Its Go to rows come from the shell's sources, not the controller: Datasets, Models and
	// Storage open in place, which a library place can't say.
	const palette = setPalette(
		new PaletteController({
			navigate: (href) => keymap.navigate(href),
			preload: preloadPlace,
			// About two screens of a section: the rest are a word away, and fewer rows keep each key
			// inside a frame.
			perSection: 20
		})
	);
	let sheet = $state(false);
	const org = $derived(outside ? null : data.shell.org);
	$effect(() =>
		keymap.register({
			places: places(org, data.shell.s3),
			shortcuts: [shortcut('sidebar', () => setCollapsed(!collapsed))]
		})
	);
	$effect(() => shellSources(palette, keymap));
	// What ⌘K searches, read once the app is idle, so the first ⌘K has it.
	$effect(() => {
		const o = org;
		if (!signedIn || !o || !data.shell.s3) return;
		const idle = window.requestIdleCallback ?? ((f: () => void) => setTimeout(f, 1000));
		const handle = idle(() => warm(o));
		return () => (window.cancelIdleCallback ?? clearTimeout)(handle as number);
	});
	// Each page worth going back to joins Recent, named by its title's first part ("mix-w0.8 ·
	// pretrain-350m · Flock" reads as the run, in its project).
	afterNavigate(async ({ to }) => {
		const kind = visitKind(to?.route.id ?? null);
		if (!signedIn || !kind || !to) return;
		await tick();
		const [label, detail] = document.title.split(' · ');
		if (!label || label === 'Flock') return;
		recent.record({
			href: to.url.pathname + (kind === 'run' ? '' : to.url.search),
			label,
			kind,
			detail: detail && detail !== 'Flock' ? detail : undefined
		});
	});
	const sidebar = $derived({
		org: data.shell.org,
		orgs: data.shell.orgs,
		projects: data.shell.projects,
		s3: data.shell.s3,
		access: data.shell.access,
		orgName: data.shell.orgName,
		orgAvatar: data.shell.orgAvatar,
		signedIn
	});

	/** On a project's pages with groups (D215), the rail links to them, as the sidebar does. */
	const groupsProject = $derived(
		data.shell.org &&
			page.params.project &&
			page.route.id?.startsWith('/(app)/[entity]/[project]') &&
			page.data.groups
			? page.params.project
			: null
	);
	const onGroups = $derived(!!page.route.id?.startsWith('/(app)/[entity]/[project]/groups'));
	/** Runs: an org's, or a project's runs (anything under a project but its groups). */
	const onRuns = $derived(
		!!page.route.id?.startsWith('/(app)/[entity]') &&
			!onGroups &&
			!page.route.id?.startsWith('/(app)/[entity]/[project]/datasets') &&
			!page.route.id?.startsWith('/(app)/[entity]/[project]/models')
	);

	// The rail's switcher keeps home and account pages in place, like the sidebar's.
	const stay = $derived(
		!page.route.id?.startsWith('/(app)/[entity]') &&
			!page.route.id?.startsWith('/(app)/orgs/') &&
			!page.route.id?.startsWith('/(app)/datasets/') &&
			!page.route.id?.startsWith('/(app)/models/') &&
			!page.route.id?.startsWith('/(app)/storage/')
	);
</script>

<!-- Past the sidebar to the page, for the keyboard: shown on the first Tab. -->
<a
	href="#content"
	class="fixed top-2 left-2 z-50 -translate-y-16 rounded-md bg-background px-3 py-1.5 text-body font-medium shadow-popover focus-visible:translate-y-0"
	>Skip to content</a
>
<div class="flex h-full">
	{#if !collapsed}
		<aside
			class="relative hidden flex-none border-r border-divider bg-sidebar md:block"
			style:width="{sidebarW}px"
		>
			<Sidebar {...sidebar} oncollapse={() => setCollapsed(true)} />
			<ResizeHandle
				value={sidebarW}
				bounds={SIDEBAR_W}
				label="Resize sidebar"
				oncollapse={() => setCollapsed(true)}
				onresize={(px) => (sidebarW = px)}
				oncommit={(px) => saveWidth(SIDEBAR_W, px)}
			/>
		</aside>
	{:else}
		<aside
			class="relative hidden w-12 flex-none flex-col items-center border-r border-divider bg-sidebar md:flex"
			aria-label="Sidebar"
		>
			<!-- The edge opens it again, as a click on the open sidebar's edge closes it: the same
			     7px target and hover line. The Show sidebar button is its keyboard way. -->
			<button
				type="button"
				tabindex="-1"
				aria-hidden="true"
				class="group/edge absolute inset-y-0 -right-[4px] z-10 w-[7px] cursor-e-resize"
				aria-label="Show sidebar"
				{@attach hint(hintWithKeys(keymap, 'Click to open', 'sidebar'))}
				onclick={() => setCollapsed(false)}
			>
				<span
					class="absolute inset-y-0 left-[3px] w-px bg-transparent transition-colors group-hover/edge:bg-border"
				></span>
			</button>
			<div class="flex h-10 flex-none items-center">
				<Button
					variant="ghost"
					size="icon-sm"
					class="text-muted-foreground hover:bg-sidebar-accent"
					aria-label="Show sidebar"
					{@attach hint(hintWithKeys(keymap, 'Show sidebar', 'sidebar'))}
					onclick={() => setCollapsed(false)}
				>
					<SidebarToggleIcon open={false} />
				</Button>
			</div>
			{#if outside && data.shell.org}
				<a
					class="mt-3 rounded-md"
					href={entityHref(data.shell.org)}
					aria-label={data.shell.orgName ?? data.shell.org}
					{@attach hint(data.shell.orgName ?? data.shell.org)}
				>
					<OrgMark name={data.shell.orgName ?? data.shell.org} src={data.shell.orgAvatar} />
				</a>
			{:else if data.shell.org}
				<Button
					variant="ghost"
					size="icon-sm"
					class={['mt-1 text-muted-foreground', onRuns && 'bg-sidebar-accent text-foreground']}
					href={entityHref(data.shell.org)}
					aria-current={onRuns ? 'page' : undefined}
					aria-label="Runs"
					{@attach hint(hintWithKeys(keymap, 'Runs', 'runs'))}
					icon="activity"
				/>
			{/if}
			{#if data.shell.s3 && data.shell.org && !outside}
				<Button
					variant="ghost"
					size="icon-sm"
					class={[
						'mt-1 text-muted-foreground',
						page.route.id?.startsWith('/(app)/datasets/') && 'bg-sidebar-accent text-foreground'
					]}
					href={datasetsHref(data.shell.org)}
					aria-label="Datasets"
					{@attach hint(hintWithKeys(keymap, 'Datasets', 'datasets'))}
					icon="database"
				/>
				<Button
					variant="ghost"
					size="icon-sm"
					class={[
						'mt-1 text-muted-foreground',
						page.route.id?.startsWith('/(app)/models/') && 'bg-sidebar-accent text-foreground'
					]}
					href={modelsHref(data.shell.org)}
					aria-label="Models"
					{@attach hint(hintWithKeys(keymap, 'Models', 'models'))}
					icon="box"
				/>
				<Button
					variant="ghost"
					size="icon-sm"
					class={[
						'mt-1 text-muted-foreground',
						page.route.id?.startsWith('/(app)/storage/') && 'bg-sidebar-accent text-foreground'
					]}
					href={storageHref(data.shell.org)}
					aria-label="Storage"
					{@attach hint(hintWithKeys(keymap, 'Storage', 'storage'))}
					icon="hard-drive"
				/>
			{/if}
			{#if groupsProject && data.shell.org}
				<!-- The project's own page, apart from the org's. -->
				<span class="my-2 h-px w-5 bg-divider" aria-hidden="true"></span>
				<Button
					variant="ghost"
					size="icon-sm"
					class={['text-muted-foreground', onGroups && 'bg-sidebar-accent text-foreground']}
					href={groupsHref(data.shell.org, groupsProject)}
					aria-label="Groups in {groupsProject}"
					aria-current={onGroups ? 'page' : undefined}
					{@attach hint('Groups')}
					icon="layers"
				/>
			{/if}
			<div class="mt-auto py-2">
				{#if signedIn}
					<WorkspaceSwitcher
						org={outside ? null : data.shell.org}
						orgs={data.shell.orgs}
						{stay}
						compact
					/>
				{:else}
					<Button
						variant="ghost"
						size="icon-sm"
						class="text-muted-foreground"
						href={loginHref(page.url)}
						data-sveltekit-reload
						aria-label="Sign in"
						{@attach hint('Sign in')}
						icon="log-in"
					/>
				{/if}
			</div>
		</aside>
	{/if}
	<div id="content" class="flex min-w-0 flex-1 flex-col outline-none" tabindex="-1">
		<header
			class="flex h-11 flex-none items-center gap-2 border-b border-divider bg-sidebar px-3 md:hidden"
		>
			<Button
				variant="ghost"
				size="icon-sm"
				class="text-muted-foreground"
				aria-label="Show sidebar"
				{@attach hint('Show sidebar')}
				onclick={() => (drawer = true)}
				icon="menu"
			/>
			<a href={resolve('/(app)')} class="flex items-center gap-2 rounded-md">
				<LogoMark class="size-4" />
				<span class="text-large font-semibold">Flock</span>
			</a>
		</header>
		{@render children()}
	</div>
</div>

{#if signedIn}
	<!-- On Home, ⌘K puts the cursor in its own field instead of opening the dialog. -->
	<KeyboardLayer
		onpalette={() => (homeField.focus && !palette.open ? homeField.focus() : palette.toggle())}
		onsheet={() => (sheet = true)}
	/>
	<CommandPalette />
	<ShortcutSheet bind:open={sheet} />
{/if}

<Sheet.Root bind:open={drawer}>
	<Sheet.Content side="left" class="w-72 gap-0 p-0" showCloseButton={false}>
		<Sheet.Title class="sr-only">Navigation</Sheet.Title>
		<Sidebar {...sidebar} drawer oncollapse={() => (drawer = false)} />
	</Sheet.Content>
</Sheet.Root>
