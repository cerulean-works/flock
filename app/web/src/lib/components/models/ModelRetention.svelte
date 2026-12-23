<script lang="ts">
	import { AutoSave, FormError, Input, SavedTick, Switch } from '@cerulean-works/ui';
	import { tick } from 'svelte';
	import { enhance } from '$app/forms';
	import Message from '#lib/components/Message.svelte';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { TRASH_DAYS } from '#lib/models.ts';
	import type { OrgInfo } from '#lib/types.ts';
	import AnchoredForm from '../AnchoredForm.svelte';

	/** Admins only: the org's model retention (D109), off by default. */
	let { org }: { org: OrgInfo } = $props();

	const saved = $derived(org.model_retention ?? null);
	const on = $derived(saved !== null);
	let keep = $derived(String(saved ?? 10));
	// Turning it off is sent at once (G4); `off` holds the switch there until it lands.
	let off = $state(false);
	const changed = $derived(off || (on && keep !== String(saved)));
	const saving = new AutoSave();
	const mutation = new Mutation({
		done: () => {
			off = false;
			saving.saved();
		}
	});
	let form = $state<HTMLFormElement>();
	const save = () => void tick().then(() => saving.save(form, changed));

	// Turning it on can start deleting versions, so it asks how many to keep first (Harry).
	let confirming = $state(false);
	let switchEl = $state<HTMLElement | null>(null);
	let first = $state('10');
	const turningOn = new Mutation({
		validate: (form) => {
			const n = Number(form.get('keep'));
			return Number.isInteger(n) && n >= 1 ? null : t('models.enterVersions');
		},
		success: () => t('models.retentionOn'),
		done: () => (confirming = false)
	});

	// A plain number field, without spinners.
	const NUMBER =
		'h-8 w-20 tabular-nums [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none';

	function flip(next: boolean) {
		if (next) {
			first = keep;
			confirming = true;
		} else if (on) {
			off = true;
			save();
		}
	}
</script>

<p class="mt-2 text-muted-foreground">
	{t('models.retentionIntro', { days: TRASH_DAYS })}
</p>
<form
	method="POST"
	action="?/modelRetention"
	class="mt-4 grid gap-3"
	bind:this={form}
	use:enhance={(input) => (changed ? mutation.enhance(input) : input.cancel())}
>
	<input type="hidden" name="keep" value={off ? '' : keep} />
	<div class="flex items-center gap-3">
		<Switch
			id="model-retention"
			bind:ref={switchEl}
			bind:checked={() => on && !off, flip}
			aria-label={t('models.retention')}
		/>
		<label for="model-retention" class="text-body"
			>{on && !off ? t('models.on') : t('models.off')}</label
		>
		{#if !on || off}<SavedTick {saving} pending={mutation.pending} />{/if}
	</div>
	<!-- The number is asked once: in the confirm form while off, here once it's on. -->
	{#if on && !off}
		<div class="flex flex-wrap items-center gap-x-2 gap-y-2 text-body">
			<Message text={t('models.keepNewest')}>
				{#snippet label(inner)}<label for="model-retention-keep">{inner}</label>{/snippet}
				{#snippet field()}
					<Input
						id="model-retention-keep"
						class={NUMBER}
						type="number"
						min="1"
						step="1"
						inputmode="numeric"
						aria-label={t('models.versionsToKeep')}
						bind:value={keep}
						onblur={save}
						onkeydown={(e) => {
							if (e.key === 'Escape') {
								keep = String(saved);
								e.currentTarget.blur();
							}
						}}
					/>
				{/snippet}
				{#snippet unit(inner)}<span>{inner}</span>{/snippet}
			</Message>
			<SavedTick {saving} pending={mutation.pending} />
		</div>
	{/if}
	<FormError error={mutation.error} />
</form>

<AnchoredForm
	bind:open={confirming}
	anchor={switchEl}
	title={t('models.turnOnRetention')}
	submit={t('models.turnOn')}
	action="?/modelRetention"
	enhance={turningOn.enhance}
	pending={turningOn.pending}
	error={turningOn.error}
	align="start"
	onclosed={() => turningOn.reset()}
>
	<label class="flex flex-wrap items-center gap-2 text-body">
		<Message text={t('models.keepNewest')}>
			{#snippet label(inner)}{inner}{/snippet}
			{#snippet field()}
				<Input
					name="keep"
					class={NUMBER}
					type="number"
					min="1"
					step="1"
					inputmode="numeric"
					aria-label={t('models.versionsToKeep')}
					bind:value={first}
				/>
			{/snippet}
			{#snippet unit(inner)}{inner}{/snippet}
		</Message>
	</label>
</AnchoredForm>
