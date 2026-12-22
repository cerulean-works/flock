<script lang="ts">
	import {
		CommandPalette,
		KeyboardLayer,
		Keymap,
		PaletteController,
		ShortcutSheet,
		SidebarState,
		setKeymap,
		setPalette,
		setSidebar
	} from '@cerulean-works/ui';
	import { tick, untrack } from 'svelte';
	import { afterNavigate, beforeNavigate, goto } from '$app/navigation';
	import { openingCurveUrl, preloadRunCurves } from '#lib/data/run-navigation.ts';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import LogoMark from '#lib/components/LogoMark.svelte';
	import Sidebar from '#lib/components/shell/Sidebar.svelte';
	import { SHORTCUTS, places } from '#lib/keys/registry.ts';
	import { homeField, preloadPlace } from '#lib/palette/context.svelte.ts';
	import { shellSources } from '#lib/palette/shell.svelte.ts';
	import { warm } from '#lib/palette/warm.svelte.ts';
	import { recent, visitIcon } from '#lib/recent.svelte.ts';
	import { SIDEBAR_W, saveWidth } from '#lib/widths.ts';
	import type { LayoutProps } from './$types';

	let { data, children }: LayoutProps = $props();

	// Wide windows show the sidebar beside the page, hidden fully by `[` (Linear's); narrow ones a
	// top bar that opens it as a drawer. Shown and width live in cookies, so the server draws the
	// page as it was left.
	const bar = setSidebar(new SidebarState());
	// The cookies' values on arrival; the state owns them after.
	untrack(() => {
		bar.open = !data.shell.collapsed;
		bar.resize(data.shell.sidebarW);
	});
	$effect(() => {
		document.cookie = `flock_sidebar=${bar.open ? 'open' : 'collapsed'}; path=/; max-age=31536000; samesite=lax`;
	});
	$effect(() => saveWidth(SIDEBAR_W, bar.width));

	beforeNavigate(({ from, to, complete }) => {
		if (
			to?.route.id !== '/(app)/[entity]/[project]/runs/[run]' ||
			from?.url.pathname === to.url.pathname
		)
			return;
		const { entity, project, run } = to.params ?? {};
		if (entity && project && run) preloadRunCurves(openingCurveUrl(entity, project, run), complete);
	});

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
			// On a settings page the settings list stands in the sidebar for the places, which the
			// palette and their keys still reach.
			places: places(org, data.shell.s3).map((p) => (settings ? { ...p, nav: false } : p))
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
	// Each page worth going back to joins Recent once it has loaded (never a 404 or a refusal), named
	// by its title's first part ("mix-w0.8 · pretrain-350m · Flock" reads as the run, in its
	// project). The list is kept per user.
	$effect(() => recent.use(String(data.shell.me?.id ?? 'public')));
	// The phone's drawer closes once a page opens from it.
	afterNavigate(() => bar.chosen());
	afterNavigate(async ({ to }) => {
		const icon = visitIcon(to?.route.id ?? null);
		if (!signedIn || !icon || !to || page.status >= 400) return;
		await tick();
		const [label, detail] = document.title.split(' · ');
		if (!label || label === 'Flock') return;
		recent.record({
			href: to.url.pathname + (icon === 'activity' ? '' : to.url.search),
			label,
			icon,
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

	const settings = $derived(
		!!page.route.id &&
			['/(app)/orgs/', '/(app)/account', '/(app)/admin'].some((r) => page.route.id!.startsWith(r))
	);
</script>

<!-- Past the sidebar to the page, for the keyboard: shown on the first Tab. -->
<a
	href="#content"
	class="fixed top-2 left-2 z-50 -translate-y-16 rounded-md bg-background px-3 py-1.5 text-body font-medium shadow-popover focus-visible:translate-y-0"
	>Skip to content</a
>
<div class="flex h-full">
	<Sidebar {...sidebar} />
	<div id="content" class="flex min-w-0 flex-1 flex-col outline-none" tabindex="-1">
		<header
			class="flex h-11 flex-none items-center gap-2 border-b border-divider bg-sidebar px-3 md:hidden"
		>
			<!-- The toggle is the page header's (or Home's own), drawn while the drawer is closed. -->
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
