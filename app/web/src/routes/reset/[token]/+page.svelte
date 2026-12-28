<script lang="ts">
	import { Button, FormError, Input, Label } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import AuthShell from '#lib/components/AuthShell.svelte';
	import { t } from '#lib/i18n/index.ts';
	import type { PageProps } from './$types';

	let { data, form }: PageProps = $props();

	let pending = $state(false);
</script>

<svelte:head>
	<title
		>{t('settings.pageTitle', {
			title: data.email ? t('settings.chooseNewPassword') : t('settings.resetLink')
		})}</title
	>
</svelte:head>

<AuthShell title={data.email ? t('settings.chooseNewPassword') : t('settings.linkExpired')}>
	{#if !data.email}
		<Button variant="outline" class="mt-7 h-9 w-full" href="/login">{t('settings.signIn')}</Button>
	{:else}
		<form
			method="POST"
			class="mt-7 grid gap-3"
			use:enhance={() => {
				pending = true;
				return async ({ update }) => {
					await update({ reset: false });
					pending = false;
				};
			}}
		>
			<!-- Also tells password managers which account the new password belongs to. -->
			<div class="grid gap-1.5">
				<Label for="username" class="text-body">{t('settings.email')}</Label>
				<Input
					id="username"
					name="username"
					autocomplete="username"
					value={data.email}
					class="h-9 bg-input/50 text-muted-foreground"
					readonly
				/>
			</div>
			<div class="grid gap-1.5">
				<Label for="password" class="text-body">{t('settings.newPassword')}</Label>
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
			<FormError error={form?.error ?? null} />
			<Button variant="primary" type="submit" class="mt-2 h-9 w-full" {pending}
				>{t('settings.setPassword')}</Button
			>
		</form>
	{/if}
</AuthShell>
