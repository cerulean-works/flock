<script lang="ts">
	import { AutoSave, FormError, Input, Label, SavedTick, Select, Switch } from '@cerulean-works/ui';
	import { tick } from 'svelte';
	import { enhance } from '$app/forms';
	import Message from '#lib/components/Message.svelte';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { AssistantTier, OrgInfo } from '#lib/types.ts';

	/**
	 * Admins only: the run groups assistant (D224) for the org, the model that proposes groups
	 * on the Auto tab and its OpenAI service tier (D230).
	 */
	let { org }: { org: OrgInfo } = $props();

	const TIERS: { value: AssistantTier; label: string; hint: string }[] = [
		{
			value: 'standard',
			label: t('groups.tierStandard'),
			hint: t('groups.tierStandardHint')
		},
		{ value: 'fast', label: t('groups.tierFast'), hint: t('groups.tierFastHint') },
		{
			value: 'ultrafast',
			label: t('groups.tierUltrafast'),
			hint: t('groups.tierUltrafastHint')
		}
	];

	/** Without an OpenAI key on the server, nothing here does anything: the form is disabled. */
	const noKey = $derived(org.assistant_available === false);
	const savedOn = $derived(org.assistant_enabled ?? false);
	const savedModel = $derived(org.assistant_model ?? '');
	const savedTier = $derived<AssistantTier>(org.assistant_tier ?? 'standard');
	let on = $derived(savedOn);
	let model = $derived(savedModel);
	let tier = $derived<string>(savedTier);
	const changed = $derived(on !== savedOn || model.trim() !== savedModel || tier !== savedTier);
	const tierLabel = $derived(TIERS.find((o) => o.value === tier)?.label ?? tier);
	// The switch and the speed save as they change, the model on Enter or when it's left (G4).
	const saving = new AutoSave();
	const mutation = new Mutation({ done: saving.saved });
	let form = $state<HTMLFormElement>();
	const save = () => void tick().then(() => saving.save(form, changed));
</script>

<p class="mt-2 text-muted-foreground">
	{t('groups.assistantAbout')}
</p>
{#if org.assistant_available === false}
	<p class="mt-2 text-body text-muted-foreground" role="status">
		<Message text={t('groups.noOpenAIKey')}>
			{#snippet code(inner)}<code>{inner}</code>{/snippet}
		</Message>
	</p>
{/if}
<form
	method="POST"
	action="?/assistant"
	class="mt-4 grid gap-4"
	bind:this={form}
	use:enhance={(input) => (changed ? mutation.enhance(input) : input.cancel())}
>
	<input type="hidden" name="enabled" value={on ? 'on' : ''} />
	<input type="hidden" name="tier" value={tier} />
	<div class="flex items-center gap-3">
		<Switch id="assistant-enabled" bind:checked={on} disabled={noKey} onCheckedChange={save} />
		<label for="assistant-enabled" class="text-body">{t('groups.turnOnAssistant')}</label>
	</div>
	<div class="flex flex-wrap items-end gap-2">
		<div class="grid gap-2">
			<Label for="assistant-model">{t('groups.proposalModel')}</Label>
			<Input
				id="assistant-model"
				name="model"
				class="w-60 font-mono text-body"
				placeholder={org.assistant_default_model ?? 'gpt-6.2-sol'}
				autocomplete="off"
				spellcheck={false}
				maxlength={128}
				disabled={noKey}
				bind:value={model}
				onblur={save}
			/>
		</div>
		<div class="grid gap-2">
			<Label for="assistant-tier">{t('groups.speed')}</Label>
			<Select.Root type="single" bind:value={tier} disabled={noKey} onValueChange={save}>
				<Select.Trigger id="assistant-tier" class="w-36">{tierLabel}</Select.Trigger>
				<Select.Content>
					{#each TIERS as o (o.value)}
						<Select.Item value={o.value} label={o.label}>
							<span class="grid">
								<span>{o.label}</span>
								<span class="text-small text-muted-foreground">{o.hint}</span>
							</span>
						</Select.Item>
					{/each}
				</Select.Content>
			</Select.Root>
		</div>
		<div class="flex h-9 items-center"><SavedTick {saving} pending={mutation.pending} /></div>
	</div>
	<p class="-mt-2 text-small text-muted-foreground">
		{t('groups.modelHelp', { model: org.assistant_default_model ?? 'gpt-6.2-sol' })}
	</p>
	<FormError error={mutation.error} />
</form>
