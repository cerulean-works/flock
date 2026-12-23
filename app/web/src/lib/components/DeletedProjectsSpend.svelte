<script lang="ts">
	import { Button, Chip, hint } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import Message from '#lib/components/Message.svelte';
	import MetaItem from '#lib/components/MetaItem.svelte';
	import MetaRow from '#lib/components/MetaRow.svelte';
	import { deletedProjectName, deletedTotals, monthSpan } from '#lib/budget.ts';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { DeletedProject } from '#lib/types.ts';
	import { dateTime, hours, money } from '#lib/utils.ts';

	/** Admins only: the spend of deleted projects, which they can leave out of the budget. */
	let { projects, currency }: { projects: DeletedProject[]; currency: string } = $props();

	const totals = $derived(deletedTotals(projects));
	const fmt = (v: number) => money(v, currency);
	const changing = new Mutation<{ deleted: DeletedProject }>({
		toastErrors: true,
		success: ({ deleted }) =>
			deleted.excluded
				? t('settings.projectLeftOut', { name: deletedProjectName(deleted) })
				: t('settings.projectCounted', { name: deletedProjectName(deleted) })
	});
</script>

<p class="mt-2 text-muted-foreground">
	{t('settings.deletedSpendNote')}
</p>

{#snippet amount(inner: string)}<span class="text-foreground tabular-nums">{inner}</span>{/snippet}

{#if projects.length}
	<MetaRow class="mt-4">
		<span
			><Message text={t('settings.countedTotal', { amount: fmt(totals.counted) })} {amount} /></span
		>
		<span
			><Message
				text={t('settings.leftOutTotal', { amount: fmt(totals.excluded) })}
				{amount}
			/></span
		>
	</MetaRow>
	<ul class="mt-2 border-t border-divider">
		{#each projects as p (p.id)}
			<li class="flex min-h-14 flex-wrap items-center gap-x-3 gap-y-1 border-b border-divider py-2">
				<div class="min-w-0 flex-1">
					<p class={['truncate font-medium', p.excluded && 'text-muted-foreground line-through']}>
						{deletedProjectName(p)}
					</p>
					<MetaRow class="mt-0.5">
						<MetaItem icon="calendar">{monthSpan(p.months)}</MetaItem>
						<MetaItem icon="clock"
							>{t('settings.nGpuHours', { hours: hours(p.gpu_hours) })}</MetaItem
						>
						<MetaItem icon="activity">{t('settings.nRuns', { n: p.runs })}</MetaItem>
						{#if p.deleted_at}
							<MetaItem icon="trash">
								{t('settings.deletedAt', { when: dateTime(p.deleted_at) })}
							</MetaItem>
						{/if}
					</MetaRow>
				</div>
				{#if p.excluded}
					<span
						class="inline-flex"
						{@attach hint(
							p.excluded_by ? t('settings.leftOutBy', { name: p.excluded_by.name }) : undefined
						)}
					>
						<Chip label={t('settings.leftOut')} />
					</span>
				{/if}
				<span class="w-28 text-right tabular-nums">{fmt(p.cost)}</span>
				<form method="POST" action="?/exclude" use:enhance={changing.enhance}>
					<input type="hidden" name="deleted" value={p.id} />
					<input type="hidden" name="excluded" value={p.excluded ? 'false' : 'true'} />
					<Button
						type="submit"
						variant="outline"
						size="sm"
						class="w-28"
						disabled={changing.pending}
						aria-label={p.excluded
							? t('settings.countNamed', { name: deletedProjectName(p) })
							: t('settings.leaveOutNamed', { name: deletedProjectName(p) })}
					>
						{p.excluded ? t('settings.countAgain') : t('settings.leaveOut')}
					</Button>
				</form>
			</li>
		{/each}
	</ul>
{:else}
	<p class="mt-4 border-y border-divider py-3 text-body text-muted-foreground">
		{t('settings.noDeletedSpend')}
	</p>
{/if}
