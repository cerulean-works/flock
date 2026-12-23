<script lang="ts">
	import { Button } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import MetaItem from '#lib/components/MetaItem.svelte';
	import MetaRow from '#lib/components/MetaRow.svelte';
	import { dismissedBy, warningText } from '#lib/budget.ts';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { BudgetWarnings } from '#lib/types.ts';
	import { dateTime, monthName } from '#lib/utils.ts';
	import { orgHref } from '#lib/workspace/url.ts';

	/** Admins only: the month's budget warnings, and those dismissed for everyone. */
	let { org, warnings }: { org: string; warnings: BudgetWarnings } = $props();

	const dismissing = new Mutation({
		toastErrors: true,
		success: () => t('settings.warningDismissed')
	});
	const restoring = new Mutation({
		toastErrors: true,
		success: () => t('settings.warningRestored')
	});
</script>

<p class="text-muted-foreground">
	{t('settings.warningsNote')}
</p>

<h3 class="mt-6 text-body font-medium text-muted-foreground">
	{monthName(warnings.month)}
</h3>
{#if warnings.warnings.length}
	<ul class="mt-2 border-t border-divider">
		{#each warnings.warnings as w (w.id)}
			<li class="flex min-h-12 items-center gap-3 border-b border-divider py-2">
				<p class="min-w-0 flex-1">
					{warningText(w)}
					{#if w.kind === 'unpriced'}<a
							class="text-link hover:underline"
							href={orgHref(org, 'budget')}>{t('settings.setPrices')}</a
						>{/if}
				</p>
				<form method="POST" action="?/dismissWarning" use:enhance={dismissing.enhance}>
					<input type="hidden" name="warning" value={w.id} />
					<input type="hidden" name="fingerprint" value={w.fingerprint} />
					<Button
						type="submit"
						variant="ghost"
						size="icon-sm"
						class="text-muted-foreground"
						aria-label={t('settings.dismissForAll')}
						disabled={dismissing.pending}
						icon="x"
					/>
				</form>
			</li>
		{/each}
	</ul>
{:else}
	<p class="mt-2 border-y border-divider py-3 text-body text-muted-foreground">
		{t('settings.noWarnings')}
	</p>
{/if}

{#if warnings.dismissed.length}
	<h3 class="mt-6 text-body font-medium text-muted-foreground">{t('settings.dismissed')}</h3>
	<ul class="mt-2 border-t border-divider">
		{#each warnings.dismissed as w (w.id)}
			<li class="flex min-h-14 items-center gap-3 border-b border-divider py-2">
				<div class="min-w-0 flex-1">
					<p>{warningText(w)}</p>
					<MetaRow class="mt-0.5">
						<MetaItem icon="calendar">{monthName(w.month)}</MetaItem>
						<MetaItem icon="eye-off">{dismissedBy(w, dateTime)}</MetaItem>
					</MetaRow>
				</div>
				<form method="POST" action="?/restoreWarning" use:enhance={restoring.enhance}>
					<input type="hidden" name="warning" value={w.id} />
					<Button type="submit" variant="outline" size="sm" disabled={restoring.pending}>
						{t('settings.showAgain')}
					</Button>
				</form>
			</li>
		{/each}
	</ul>
{/if}
