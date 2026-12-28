<script lang="ts" module>
	/** A floating pager's pill, under a list that loads in place (Home's feed, a dataset's rows).
	 * It drops ui Pager's room for the widest range ("8,888–8,888"): in a pill, that room reads
	 * as a gap before "of N". */
	export const PAGER_PILL =
		'flex h-10 items-center gap-1 rounded-xl bg-popover py-1 pr-1 pl-3.5 text-body tabular-nums shadow-popover dark:ring-1 dark:ring-border [&_[data-widest]]:hidden';
</script>

<script lang="ts">
	import { Button, hint } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import PageSizeMenu from './PageSizeMenu.svelte';
	import PagerRange from './PagerRange.svelte';

	interface Props {
		/** The rows shown, 1-based, and how many there are (`many` while more can load). */
		from: number;
		to: number;
		total: string;
		label: string;
		/** Newer and older pages; absent when there's none that way. */
		onprev?: () => void;
		onnext?: () => void;
		pending?: boolean;
		failed?: boolean;
		/** Rows to a page, the sizes offered and what's counted ("Runs per page"). */
		size?: number;
		sizes?: readonly number[];
		sizeLabel?: string;
		onsize?: (size: number) => void;
	}

	let {
		from,
		to,
		total,
		label,
		onprev,
		onnext,
		pending = false,
		failed = false,
		size,
		sizes = [],
		sizeLabel = t('lists.rowsPerPage'),
		onsize
	}: Props = $props();

	let nav = $state<HTMLElement>();

	/** Turns the page, then shows its top: the list scrolls in the page's main area. */
	async function turn(go?: () => void | Promise<void>) {
		await go?.();
		nav?.closest('main')?.scrollTo({ top: 0 });
	}
</script>

<!-- The runs table's floating pager (Gate 2), for a list that loads as it pages: the same pill,
     the same buttons. Its place (pinned at the scroll's foot) is the page's to set. -->
<nav bind:this={nav} class={PAGER_PILL} aria-label={label}>
	<PagerRange {from} {to} />
	<!-- A total only once it's known: the feed loads as it pages. -->
	{#if total !== 'many'}<span class="mr-1 text-muted-foreground"
			>{t('lists.ofTotal', { total: Number(total) })}</span
		>{:else}<span class="mr-1"></span>{/if}
	<Button
		variant="ghost"
		size="icon-sm"
		disabled={!onprev}
		class="disabled:opacity-40"
		aria-label={t('lists.previousPage')}
		{@attach hint(t('lists.previousPage'))}
		onclick={() => turn(onprev)}
		icon="chevron-left"
	/>
	<Button
		variant="ghost"
		size="icon-sm"
		disabled={!onnext}
		class="disabled:opacity-40"
		{pending}
		aria-label={t('lists.nextPage')}
		{@attach hint(t('lists.nextPage'))}
		onclick={() => turn(onnext)}
		icon="chevron-right"
	/>
	{#if size && onsize}
		<PageSizeMenu {size} {sizes} label={sizeLabel} onsize={(n) => turn(() => onsize(n))} />
	{/if}
	{#if failed}<span class="px-2 text-destructive">{t('lists.moreFailed')}</span>{/if}
</nav>
