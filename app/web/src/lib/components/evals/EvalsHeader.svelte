<script lang="ts">
	import type { Snippet } from 'svelte';
	import { goto } from '$app/navigation';
	import PageHeader from '#lib/components/PageHeader.svelte';
	import * as Tabs from '#lib/components/ui/tabs/index.js';
	import { evalsCompareHref, evalsHref } from '#lib/leaderboard.ts';

	/**
	 * The org's Evals (E7): its title row, and a view bar with the section's two tabs, Leaderboard
	 * and Compare, and the tab's own controls at the right.
	 */
	interface Props {
		org: string;
		tab: 'leaderboard' | 'compare';
		/** The title row's last step after Evals (a pair's names on Compare). */
		title?: string;
		/** The view bar's right side. */
		controls?: Snippet;
	}

	let { org, tab, title, controls }: Props = $props();

	const TABS = [
		{ value: 'leaderboard', label: 'Leaderboard' },
		{ value: 'compare', label: 'Compare' }
	] as const;
</script>

<PageHeader
	title={title ?? 'Evals'}
	org={false}
	trail={title ? [{ label: 'Evals', href: evalsHref(org) }] : []}
>
	{#snippet toolbar()}
		<div class="flex min-w-0 flex-1 items-center gap-1">
			<Tabs.Root
				value={tab}
				onValueChange={(v) => void goto(v === 'compare' ? evalsCompareHref(org) : evalsHref(org))}
				class="min-w-0"
			>
				<Tabs.List aria-label="Evals">
					{#each TABS as t (t.value)}
						<Tabs.Trigger value={t.value}>{t.label}</Tabs.Trigger>
					{/each}
				</Tabs.List>
			</Tabs.Root>
			<div class="ml-auto flex flex-none items-center gap-0.5">{@render controls?.()}</div>
		</div>
	{/snippet}
</PageHeader>
