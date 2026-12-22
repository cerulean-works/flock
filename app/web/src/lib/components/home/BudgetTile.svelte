<script lang="ts">
	import { StatTile } from '@cerulean-works/ui';
	import type { Budget } from '#lib/types.ts';
	import { money } from '#lib/utils.ts';
	import { orgHref } from '#lib/workspace/url.ts';

	let { budget }: { budget: Budget } = $props();

	// Short, so the figure and its "of … left" fit the tile at 1280.
	const fmt = $derived((v: number) => money(v, budget.currency, { compact: true }));
	const used = $derived(budget.budget ? budget.spent / budget.budget : 0);
	const over = $derived(budget.remaining != null && budget.remaining < 0);
</script>

<!-- What's left of the month's budget, of how much, and a bar as long as the month spent:
     quiet while fine, amber from 80%, red over. -->
{#if budget.budget && budget.remaining != null}
	<StatTile
		title="Budget"
		value={fmt(Math.abs(budget.remaining))}
		total={fmt(budget.budget)}
		unit={over ? 'over' : 'left'}
		meter={used}
		tone={over ? 'failed' : used >= 0.8 ? 'warn' : 'default'}
		href={orgHref(budget.org, 'budget')}
	/>
{:else}
	<StatTile
		title="Budget"
		value={fmt(budget.spent)}
		unit="spent this month"
		href={orgHref(budget.org, 'budget')}
	/>
{/if}
