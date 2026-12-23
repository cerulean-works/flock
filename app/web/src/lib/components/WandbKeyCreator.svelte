<script lang="ts">
	import { Button, FormError, Input } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import AnchoredForm from './AnchoredForm.svelte';
	import SecretField from './SecretField.svelte';

	/**
	 * `named` asks what the key is for, in a small form opened from the button (G4); otherwise
	 * the button makes one called "default" at once.
	 */
	let { named = false }: { named?: boolean } = $props();

	// Shown once: Flock keeps only a hash of it. Shown as the server gives it, never parsed.
	let key = $state<string | null>(null);
	let open = $state(false);
	const mutation = new Mutation<{ key: string; name: string }>({
		success: ({ name }) => t('settings.wandbKeyCreated', { name }),
		done: (data) => {
			key = data.key;
			open = false;
		}
	});
</script>

{#if key}
	<div class="grid gap-2">
		<SecretField label={t('settings.wandbKey')} value={key} copy labelled={false} />
		<p class="text-body text-muted-foreground">{t('settings.copyNow')}</p>
	</div>
{:else if named}
	<AnchoredForm
		bind:open
		title={t('settings.newWandbKey')}
		submit={t('settings.createKey')}
		action="/account?/createKey"
		enhance={mutation.enhance}
		pending={mutation.pending}
		error={mutation.error}
		align="start"
		onclosed={() => mutation.reset()}
	>
		{#snippet trigger(props)}
			<Button {...props} variant="outline" icon="key-round">{t('settings.createWandbKey')}</Button>
		{/snippet}
		<Input
			name="name"
			placeholder={t('settings.keyNameExample')}
			class="h-8"
			aria-label={t('settings.keyName')}
			autocomplete="off"
			maxlength={128}
		/>
	</AnchoredForm>
{:else}
	<form
		method="POST"
		action="/account?/createKey"
		class="flex flex-wrap items-center gap-2"
		use:enhance={mutation.enhance}
	>
		<Button type="submit" variant="outline" pending={mutation.pending} icon="key-round">
			{t('settings.createWandbKey')}
		</Button>
		<FormError error={mutation.error} />
	</form>
{/if}
