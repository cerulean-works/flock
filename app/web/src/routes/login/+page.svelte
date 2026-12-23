<script lang="ts">
	import { Button, Input, Label } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import { page } from '$app/state';
	import AuthDivider from '#lib/components/AuthDivider.svelte';
	import AuthShell from '#lib/components/AuthShell.svelte';
	import ProviderButton from '#lib/components/ProviderButton.svelte';
	import { t } from '#lib/i18n/index.ts';
	import type { PageProps } from './$types';

	let { data, form }: PageProps = $props();

	// A failed sign-in with a provider comes back here with `error` (a reason) and `message` (for people).
	const refused = $derived(
		page.url.searchParams.get('message') ?? page.url.searchParams.get('error')
	);
	let pending = $state(false);
</script>

<svelte:head>
	<title>{t('settings.pageTitle', { title: t('settings.signIn') })}</title>
</svelte:head>

<AuthShell title={t('settings.signInTitle')}>
	{#if refused}
		<p class="mt-6 rounded-lg bg-destructive/10 px-3 py-2 text-body text-destructive" role="alert">
			{t('settings.providerFailedWhy', { reason: refused })}
		</p>
	{/if}

	{#if data.google || data.github}
		<div class="mt-7 grid gap-3">
			{#if data.google}<ProviderButton provider="google" next={data.next} />{/if}
			{#if data.github}<ProviderButton provider="github" next={data.next} />{/if}
		</div>
		<AuthDivider />
	{/if}

	<form
		method="POST"
		class={['grid gap-3', !(data.google || data.github) && 'mt-7']}
		use:enhance={() => {
			pending = true;
			return async ({ update }) => {
				await update({ reset: false });
				pending = false;
			};
		}}
	>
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
				autocomplete="current-password"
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
			>{t('settings.signIn')}</Button
		>
	</form>
</AuthShell>
