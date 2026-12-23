<script lang="ts" generics="T extends string">
	import {
		Button,
		DetailPaneToggle,
		DetailSplit,
		PageHeader,
		Tabs,
		detailPane,
		hint
	} from '@cerulean-works/ui';
	import type { Snippet } from 'svelte';
	import { getComments } from '#lib/comments.svelte.ts';
	import type { Crumb } from '#lib/storage.ts';
	import { t } from '#lib/i18n/index.ts';
	import { trailTo } from '#lib/trail.ts';

	interface Props {
		/** The thing's name, the trail's last step. */
		title: string;
		/** The steps before it, such as Datasets › pretrain. */
		trail?: Crumb[];
		/** Lead the trail with the org (off on Datasets, Models and Storage). */
		org?: boolean;
		/** Beside the title: the version picker, muted words. */
		badges?: Snippet;
		/** At the right of the title row. */
		actions?: Snippet;
		/** The view bar's tabs; without them the page has no view bar. */
		tabs?: readonly { value: T; label: string }[];
		tab?: T;
		ontab?: (tab: T) => void;
		/** What the tabs are of, for screen readers. */
		tabsLabel?: string;
		/** The view bar's right side (the title row's, without tabs): the page's actions, quiet. */
		controls?: Snippet;
		/** The properties pane: right of the content, folded into a Details row above it on a
		 * phone. `]` hides it. */
		properties?: Snippet;
		/** Muted beside the phone's Details row: the one or two facts worth seeing folded. */
		summary?: Snippet;
		/** The content runs to the edges, as a full-page table does: no gutter or top padding. */
		flush?: boolean;
		/** The content fills the page and scrolls itself (charts, a log): flush, no bottom room. */
		fill?: boolean;
		/** The content, the part that scrolls. */
		children: Snippet;
	}

	let {
		title,
		trail = [],
		org = false,
		badges,
		actions,
		tabs,
		tab,
		ontab,
		tabsLabel,
		controls,
		properties,
		summary,
		flush = false,
		fill = false,
		children
	}: Props = $props();

	const comments = getComments();
</script>

<!--
	A thing's page (a dataset, a model, an object, a run), Linear's issue page: the trail ending
	in its name, a view bar with its tabs and actions, the content, and its properties in a pane
	at the right.
-->
{#snippet toggle()}
	{#if properties && comments?.active}
		<!-- Comments have the pane's place: a press gives it back. -->
		<Button
			variant="quiet"
			size="icon-bar"
			icon="panel-right"
			class="max-md:hidden"
			aria-label={t('common.showProperties')}
			{@attach hint(t('common.showProperties'))}
			onclick={() => {
				comments.toggle();
				detailPane.open = true;
			}}
		/>
	{:else if properties}<DetailPaneToggle />{/if}
{/snippet}

<!-- With tabs, the view bar holds them and the actions; without, the actions join the title row. -->
{#snippet bar()}
	<Tabs.Root value={tab} onValueChange={(v) => ontab?.(v as T)} class="min-w-0">
		<Tabs.List aria-label={tabsLabel}>
			{#each tabs ?? [] as { value, label } (value)}
				<Tabs.Trigger {value}>{label}</Tabs.Trigger>
			{/each}
		</Tabs.List>
	</Tabs.Root>
	<div class="ml-auto flex flex-none items-center gap-0.5">
		{#if controls}{@render controls()}{/if}
		<!-- On a tab without the pane its place stays, so the actions don't move from tab to tab. -->
		{#if properties}{@render toggle()}{:else}<span class="size-7 max-md:hidden" aria-hidden="true"
			></span>{/if}
	</div>
{/snippet}

{#snippet headerActions()}
	{#if actions}{@render actions()}{/if}
	{#if !tabs}
		<div class="flex items-center gap-0.5">
			{#if controls}{@render controls()}{/if}
			{@render toggle()}
		</div>
	{/if}
{/snippet}

<div class="flex min-h-0 flex-1 flex-col">
	<PageHeader
		{title}
		breadcrumbs={trailTo(title, { steps: trail, org })}
		{badges}
		actions={headerActions}
		toolbar={tabs ? bar : undefined}
	/>
	<!-- Open comments take the properties' place: beside both, the content has no room. -->
	<DetailSplit pane={comments?.active ? undefined : properties} {summary}>
		{#if fill}
			<main class="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
				{@render children()}
			</main>
		{:else}
			<!-- It scrolls itself, as every page's main does (the pagers scroll it back to the top). -->
			<main
				class={[
					'@container relative min-h-0 min-w-0 flex-1 overflow-y-auto',
					!flush && 'px-5 pt-5'
				]}
			>
				<!-- The bottom room is inside, not the scroll's padding: that would hold a floating
				     pager that far off the scroll's foot. -->
				<div class="pb-16">{@render children()}</div>
			</main>
		{/if}
	</DetailSplit>
</div>
