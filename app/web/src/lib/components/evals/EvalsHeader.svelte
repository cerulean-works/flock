<script lang="ts">
	import { PageHeader, Tabs } from '@cerulean-works/ui';
	import type { Snippet } from 'svelte';
	import { goto } from '$app/navigation';
	import { t } from '#lib/i18n/index.ts';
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
		{ value: 'leaderboard', label: t('evals.leaderboard') },
		{ value: 'compare', label: t('evals.compare') }
	] as const;
</script>

<PageHeader
	title={title ?? t('common.evals')}
	breadcrumbs={title ? [{ label: t('common.evals'), href: evalsHref(org) }] : []}
>
	{#snippet toolbar()}
		<div class="flex min-w-0 flex-1 items-center gap-1">
			<Tabs.Root
				value={tab}
				onValueChange={(v) => void goto(v === 'compare' ? evalsCompareHref(org) : evalsHref(org))}
				class="min-w-0"
			>
				<Tabs.List aria-label={t('common.evals')}>
					{#each TABS as { value, label } (value)}
						<Tabs.Trigger {value}>{label}</Tabs.Trigger>
					{/each}
				</Tabs.List>
			</Tabs.Root>
			<div class="ml-auto flex flex-none items-center gap-0.5">{@render controls?.()}</div>
		</div>
	{/snippet}
</PageHeader>
