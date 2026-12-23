<script lang="ts">
	import { Button, Input, Label } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import AuthDivider from '#lib/components/AuthDivider.svelte';
	import AuthShell from '#lib/components/AuthShell.svelte';
	import ProviderButton from '#lib/components/ProviderButton.svelte';
	import OrgIdentityFields from '#lib/components/OrgIdentityFields.svelte';
	import WandbImportFields from '#lib/components/WandbImportFields.svelte';
	import { t } from '#lib/i18n/index.ts';
	import type { PageProps, SubmitFunction } from './$types';

	let { data, form }: PageProps = $props();

	const STEPS = 2;
	const step = $derived(data.step === 'account' ? 0 : 1);

	let displayName = $derived(form?.displayName ?? '');
	let orgId = $derived(form?.org ?? '');
	let importing = $derived(!!form?.wandb);
	let pending = $state(false);
	const submit: SubmitFunction = () => {
		pending = true;
		return async ({ update }) => {
			await update({ reset: false });
			pending = false;
		};
	};
</script>

<svelte:head>
	<title>{t('settings.setUp')}</title>
</svelte:head>

<AuthShell title={step === 0 ? t('settings.setUp') : t('settings.createYourWorkspace')}>
	<!-- Where the walkthrough is: one bar per step, filled once reached. -->
	<div
		class="mx-auto mt-4 flex w-16 gap-1.5"
		role="img"
		aria-label={t('settings.stepOf', { step: step + 1, steps: STEPS })}
	>
		{#each { length: STEPS }, i (i)}
			<span class={['h-1 flex-1 rounded-full', i <= step ? 'bg-foreground' : 'bg-border']}></span>
		{/each}
	</div>

	{#if data.step === 'account'}
		{#if data.google}
			<div class="mt-7">
				<ProviderButton provider="google" label={t('settings.setUpGoogle')} />
			</div>
			<AuthDivider />
		{/if}

		<form
			method="POST"
			action="?/account"
			class={['grid gap-3', !data.google && 'mt-7']}
			use:enhance={submit}
		>
			<div class="grid gap-1.5">
				<Label for="name" class="text-body">{t('common.name')}</Label>
				<Input
					id="name"
					name="name"
					autocomplete="name"
					value={form?.name ?? ''}
					class="h-9"
					required
				/>
			</div>
			<div class="grid gap-1.5">
				<Label for="email" class="text-body">{t('settings.email')}</Label>
				<Input
					id="email"
					name="email"
					type="email"
					autocomplete="email"
					value={form?.email ?? ''}
					class="h-9"
					required
				/>
			</div>
			<div class="grid gap-1.5">
				<Label for="password" class="text-body">{t('settings.password')}</Label>
				<Input
					id="password"
					name="password"
					type="password"
					autocomplete="new-password"
					minlength={8}
					class="h-9"
					required
				/>
			</div>
			{#if form?.error}
				<p class="text-body text-destructive" role="alert">
					{t('settings.errorSentence', { error: form.error })}
				</p>
			{/if}
			<Button variant="primary" type="submit" class="mt-2 h-9 w-full" {pending}
				>{t('settings.createAccount')}</Button
			>
		</form>
	{:else}
		<form method="POST" action="?/workspace" class="mt-7 grid gap-3" use:enhance={submit}>
			<OrgIdentityFields bind:displayName bind:id={orgId} large />
			<WandbImportFields org={orgId.trim()} bind:on={importing} entity={form?.entity ?? ''} large />
			{#if form?.error}
				<p class="text-body text-destructive" role="alert">
					{t('settings.errorSentence', { error: form.error })}
				</p>
			{/if}
			<Button variant="primary" type="submit" class="mt-2 h-9 w-full" {pending}
				>{t('settings.createWorkspace')}</Button
			>
		</form>
	{/if}
</AuthShell>
