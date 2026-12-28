<script lang="ts">
	import { PageHeader } from '@cerulean-works/ui';
	import type { Snippet } from 'svelte';
	import type { HTMLAttributes } from 'svelte/elements';
	import type { Crumb } from '#lib/storage.ts';
	import { trailTo } from '#lib/trail.ts';

	interface Props extends HTMLAttributes<HTMLElement> {
		title: string;
		/** The steps between the org (and project) and the title, such as Datasets › pretrain. */
		trail?: Crumb[];
		/** Lead the trail with the org (off on Datasets, Models and Storage). */
		org?: boolean;
		/** Beside the title: a ⋯ menu, a badge, a muted word. */
		badges?: Snippet;
		/** At the right of the title row: the page's own buttons. */
		actions?: Snippet;
		/** Before the actions: the list's filters, views, a URI to copy. */
		controls?: Snippet;
		/** Under the title: the list's view bar (its filters in use). */
		toolbar?: Snippet;
		/** The list, or what stands in for it (an empty state). */
		children: Snippet;
	}

	let {
		title,
		trail = [],
		org = true,
		badges,
		actions,
		controls,
		toolbar,
		children,
		...main
	}: Props = $props();
</script>

<!--
	Every list page (an org's runs, datasets, models, storage and a bucket's objects): the header
	with the page's controls and buttons, and the list under it, the only part that scrolls. The
	list is the page's `<main>`, which its tables and pagers scroll. A ui DataTable given
	`min-h-0 flex-1` fills it to the window's foot and scrolls itself, so its header stays at the
	top; a pager floats over its rows, never in a band under them.
-->
{#snippet both()}
	{#if controls}{@render controls()}{/if}
	{#if actions}{@render actions()}{/if}
{/snippet}

<div class="flex min-h-0 flex-1 flex-col">
	<PageHeader
		{title}
		breadcrumbs={trailTo(title, { steps: trail, org })}
		{badges}
		actions={controls || actions ? both : undefined}
		{toolbar}
	/>
	<main
		{...main}
		class={[
			'relative flex min-h-0 flex-1 flex-col overflow-y-auto pb-10 has-[>[data-slot=data-table].flex-1]:pb-0',
			main.class
		]}
	>
		{@render children()}
	</main>
</div>
