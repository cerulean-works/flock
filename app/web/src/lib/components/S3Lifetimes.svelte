<script lang="ts">
	import { AutoSave, FormError, Label, SavedTick, Select } from '@cerulean-works/ui';
	import { tick } from 'svelte';
	import { enhance } from '$app/forms';
	import Message from '#lib/components/Message.svelte';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { MAX_LIFETIMES, ephemeralChoices, fits, lifetimeLabel } from '#lib/s3.ts';
	import type { OrgInfo } from '#lib/types.ts';

	let { org }: { org: OrgInfo } = $props();

	const key = (seconds: number | null) => String(seconds ?? 'never');
	const maximumLabel = (seconds: number | null) =>
		seconds === null ? t('s3.noLimit') : lifetimeLabel(seconds);
	let max = $derived(key(org.s3_key_max_ttl));
	let ephemeral = $derived(String(org.s3_ephemeral_ttl));
	const maxSeconds = $derived(max === 'never' ? null : Number(max));
	const choices = $derived(ephemeralChoices(maxSeconds, org.s3_ephemeral_ttl));
	$effect(() => {
		// Lowering the maximum below the ephemeral lifetime lowers that too.
		if (!fits(Number(ephemeral), maxSeconds)) ephemeral = String(maxSeconds);
	});
	const changed = $derived(
		max !== key(org.s3_key_max_ttl) || ephemeral !== String(org.s3_ephemeral_ttl)
	);
	// Each choice saves as it's made (G4).
	const saving = new AutoSave();
	const mutation = new Mutation({ done: saving.saved });
	let form = $state<HTMLFormElement>();
	const save = () => void tick().then(() => saving.save(form, changed));
</script>

<p class="text-muted-foreground">
	<Message text={t('s3.lifetimesIntro')}>
		{#snippet code(inner)}<code class="font-mono text-small">{inner}</code>{/snippet}
	</Message>
</p>
<form
	method="POST"
	action="?/s3Lifetimes"
	class="mt-4 grid gap-3"
	bind:this={form}
	use:enhance={(input) => (changed ? mutation.enhance(input) : input.cancel())}
>
	<input type="hidden" name="max" value={max} />
	<input type="hidden" name="ephemeral" value={ephemeral} />
	<div class="flex flex-wrap items-end gap-2">
		<div class="grid gap-2">
			<Label for="s3-ephemeral">{t('s3.ephemeralLast')}</Label>
			<Select.Root type="single" bind:value={ephemeral} onValueChange={save}>
				<Select.Trigger id="s3-ephemeral" class="w-36">
					{lifetimeLabel(Number(ephemeral))}
				</Select.Trigger>
				<Select.Content>
					{#each choices as choice (choice.seconds)}
						<Select.Item value={String(choice.seconds)} label={choice.label}>
							{choice.label}
						</Select.Item>
					{/each}
				</Select.Content>
			</Select.Root>
		</div>
		<div class="grid gap-2">
			<Label for="s3-max">{t('s3.maximum')}</Label>
			<Select.Root type="single" bind:value={max} onValueChange={save}>
				<Select.Trigger id="s3-max" class="w-36">
					{maximumLabel(maxSeconds)}
				</Select.Trigger>
				<Select.Content>
					{#each MAX_LIFETIMES as seconds (seconds)}
						<Select.Item value={key(seconds)} label={maximumLabel(seconds)}>
							{maximumLabel(seconds)}
						</Select.Item>
					{/each}
				</Select.Content>
			</Select.Root>
		</div>
		<div class="flex h-9 items-center"><SavedTick {saving} pending={mutation.pending} /></div>
	</div>
	<FormError error={mutation.error} />
</form>
