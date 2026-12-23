<script lang="ts">
	import { Button, FormError, Input, Label } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { Billing } from '#lib/types.ts';
	import { hours } from '#lib/utils.ts';

	/** Admins change the budget and prices; members see them. */
	let {
		billing,
		admin,
		credits = false
	}: {
		billing: Billing;
		admin: boolean;
		/** The NCHC credit dashboard stands in for the budget: only rates, in credits per GPU hour. */
		credits?: boolean;
	} = $props();

	// Every GPU type the org's runs used, and any priced ahead of use.
	const types = $derived.by(() => {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- local to this computation
		const seen = new Map(billing.gpu_types.map((g) => [g.gpu_type.toLowerCase(), g]));
		for (const r of billing.rates)
			if (!seen.has(r.gpu_type.toLowerCase()))
				seen.set(r.gpu_type.toLowerCase(), { ...r, gpu_hours: 0, runs: 0 });
		return [...seen.values()].sort((a, b) => b.gpu_hours - a.gpu_hours);
	});

	let newType = $state('');
	let newRate = $state<number | null>(null);
	const saving = new Mutation({
		success: () => (credits ? t('settings.ratesSaved') : t('settings.budgetSaved')),
		done: () => {
			newType = '';
			newRate = null;
		}
	});

	// Narrow screens give the GPU its own line, with its hours and price under it.
	const GRID =
		'grid grid-cols-[minmax(0,1fr)_128px] sm:grid-cols-[minmax(0,1fr)_96px_64px_144px] items-center gap-x-4 gap-y-1';
</script>

<form method="POST" action="?/billing" class="mt-4 grid gap-6" use:enhance={saving.enhance}>
	{#if credits}
		<!-- Kept as they are: the wallet, not a monthly budget, is what's watched. -->
		<input type="hidden" name="monthly_budget" value={billing.monthly_budget ?? ''} />
		<input type="hidden" name="currency" value={billing.currency} />
	{:else}
		<fieldset class="flex flex-wrap items-end gap-3" disabled={!admin}>
			<div class="grid gap-2">
				<Label for="monthly-budget">{t('settings.monthlyBudget')}</Label>
				<Input
					id="monthly-budget"
					name="monthly_budget"
					type="number"
					min="0"
					step="any"
					class="w-44"
					placeholder={t('settings.noBudget')}
					value={billing.monthly_budget ?? ''}
				/>
			</div>
			<div class="grid gap-2">
				<Label for="currency">{t('settings.currency')}</Label>
				<Input
					id="currency"
					name="currency"
					class="w-20 uppercase"
					maxlength={3}
					autocomplete="off"
					spellcheck="false"
					value={billing.currency}
				/>
			</div>
		</fieldset>
	{/if}

	<div>
		<h3 class="text-body font-medium text-muted-foreground">
			{credits ? t('settings.creditsPerHour') : t('settings.pricePerHour')}
		</h3>
		<div class="mt-2 border-t border-divider">
			<div
				class={[GRID, 'h-9 border-b border-divider text-small font-medium text-muted-foreground']}
			>
				<span>{t('settings.gpu')}</span>
				<span class="hidden text-right sm:block">{t('settings.gpuHours')}</span>
				<span class="hidden text-right sm:block">{t('common.runs')}</span>
				<span>{t('settings.price')}</span>
			</div>
			<fieldset disabled={!admin}>
				<ul>
					{#each types as gpu (gpu.gpu_type)}
						<li class={[GRID, 'min-h-11 border-b border-divider py-1.5']}>
							<label for="rate-{gpu.gpu_type}" class="truncate font-medium max-sm:col-span-2">
								{gpu.gpu_type}
							</label>
							<span class="text-muted-foreground tabular-nums sm:text-right">
								{hours(gpu.gpu_hours)}<span class="ml-1 sm:hidden">{t('settings.gpuHours')}</span>
							</span>
							<span class="hidden text-right text-muted-foreground tabular-nums sm:block">
								{gpu.runs.toLocaleString('en-US')}
							</span>
							<Input
								id="rate-{gpu.gpu_type}"
								name="rate:{gpu.gpu_type}"
								aria-label={credits
									? t('settings.creditsOf', { type: gpu.gpu_type })
									: t('settings.priceOf', { type: gpu.gpu_type })}
								type="number"
								min="0"
								step="any"
								class="h-8"
								placeholder={credits ? t('settings.noRate') : t('settings.noPrice')}
								value={gpu.hourly_cost ?? ''}
							/>
						</li>
					{:else}
						<li class="border-b border-divider py-3 text-body text-muted-foreground">
							{t('settings.noGpus')}
						</li>
					{/each}
					{#if admin}
						<li class={[GRID, 'min-h-11 border-b border-divider py-1.5']}>
							<Input
								name="new_type"
								class="h-8"
								placeholder={t('settings.addGpu')}
								aria-label={t('settings.gpuToPrice')}
								autocomplete="off"
								spellcheck="false"
								maxlength={64}
								bind:value={newType}
							/>
							<!-- On a phone the type and its price share the row. -->
							<span class="hidden sm:block"></span>
							<span class="hidden sm:block"></span>
							<Input
								name="new_rate"
								type="number"
								min="0"
								step="any"
								class="h-8"
								placeholder={t('settings.example', { value: credits ? '160' : '2.50' })}
								aria-label={t('settings.itsPrice')}
								bind:value={newRate}
							/>
						</li>
					{/if}
				</ul>
			</fieldset>
		</div>
		<p class="mt-2 text-body text-muted-foreground">
			{credits ? t('settings.ratesNote') : t('settings.pricesNote')}
		</p>
	</div>

	{#if admin}
		<div class="grid gap-2">
			<FormError error={saving.error} />
			<div>
				<Button type="submit" variant="outline" pending={saving.pending}>{t('common.save')}</Button>
			</div>
		</div>
	{/if}
</form>
