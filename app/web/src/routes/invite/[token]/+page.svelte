<script lang="ts">
	import { Button, FormError, Input, Label, hint } from '@cerulean-works/ui';
	import { enhance, type SubmitFunction } from '$app/forms';
	import { page } from '$app/state';
	import AuthDivider from '#lib/components/AuthDivider.svelte';
	import AuthShell from '#lib/components/AuthShell.svelte';
	import ProviderButton from '#lib/components/ProviderButton.svelte';
	import LogoMark from '#lib/components/LogoMark.svelte';
	import Message from '#lib/components/Message.svelte';
	import OrgMark from '#lib/components/shell/OrgMark.svelte';
	import { t } from '#lib/i18n/index.ts';
	import { PROVIDER_NAMES } from '#lib/types.ts';
	import type { PageProps } from './$types';

	let { data, form, params }: PageProps = $props();

	const here = $derived(page.url.pathname);
	const loginHref = $derived(`/login?${new URLSearchParams({ next: here })}`);
	const admin = $derived(data.invite?.role === 'admin');

	const join = $derived(data.invite && t('settings.join', { org: data.invite.org_display_name }));

	let pending = $state(false);
	const submitting: SubmitFunction = () => {
		pending = true;
		return async ({ update }) => {
			await update({ reset: false });
			pending = false;
		};
	};
</script>

<svelte:head>
	<title>{t('settings.pageTitle', { title: join ?? t('settings.invitation') })}</title>
</svelte:head>

<AuthShell title={join ?? t('settings.inviteExpired')}>
	{#snippet mark()}
		{#if data.invite}
			<span {@attach hint(t('settings.joinsAs', { email: data.invite.email, admin }))}>
				<OrgMark
					name={data.invite.org_display_name}
					src={data.invite.org_avatar_url}
					class="size-10 text-title"
				/>
			</span>
		{:else}
			<LogoMark class="size-8" />
		{/if}
	{/snippet}

	{#if !data.invite}
		<Button variant="outline" class="mt-7 h-9 w-full" href="/">{t('settings.goToFlock')}</Button>
	{:else}
		{@const invite = data.invite}
		{#if data.user && data.user.email === invite.email}
			<form method="POST" action="?/join" class="mt-7 grid gap-3" use:enhance={submitting}>
				<input type="hidden" name="org" value={invite.org} />
				<FormError error={form?.error ?? null} />
				<Button variant="primary" type="submit" class="h-9 w-full" {pending}>
					{t('settings.joinAs', { admin })}
				</Button>
			</form>
		{:else if data.user}
			<p class="mt-7 rounded-lg bg-muted px-3 py-2 text-body leading-relaxed text-muted-foreground">
				<Message
					text={t('settings.otherAccount', { email: data.user.email, invited: invite.email })}
				>
					{#snippet email(inner)}<span class="text-foreground">{inner}</span>{/snippet}
				</Message>
			</p>
			<form method="POST" action="/logout?{new URLSearchParams({ next: here })}" class="mt-3">
				<Button variant="primary" type="submit" class="h-9 w-full"
					>{t('settings.signOutContinue')}</Button
				>
			</form>
		{:else if invite.account_exists}
			<div class="mt-7 grid gap-3">
				<Button variant="primary" class="h-9 w-full" href={loginHref}
					>{t('settings.signInAs', { email: invite.email })}</Button
				>
				{#if data.google}<ProviderButton provider="google" invite={params.token} />{/if}
				{#if data.github}<ProviderButton provider="github" invite={params.token} />{/if}
			</div>
		{:else}
			{#if data.google || data.github}
				<div class="mt-7 grid gap-3">
					{#each ['google', 'github'] as const as provider (provider)}
						{#if data[provider]}
							{@const name = PROVIDER_NAMES[provider]}
							<div
								{@attach hint(
									t('settings.useProviderFor', { provider: name, email: invite.email })
								)}
							>
								<ProviderButton
									{provider}
									label={t('settings.joinWith', { provider: name })}
									invite={params.token}
								/>
							</div>
						{/if}
					{/each}
				</div>
				<AuthDivider />
			{/if}

			<form
				method="POST"
				action="?/register"
				class={['grid gap-3', !(data.google || data.github) && 'mt-7']}
				use:enhance={submitting}
			>
				<input type="hidden" name="org" value={invite.org} />
				<div class="grid gap-1.5">
					<Label for="email" class="text-body">{t('settings.email')}</Label>
					<Input id="email" value={invite.email} class="h-9" readonly disabled />
				</div>
				<div class="grid gap-1.5">
					<Label for="name" class="text-body">{t('common.name')}</Label>
					<Input
						id="name"
						name="name"
						autocomplete="name"
						value={form && 'name' in form ? form.name : ''}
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
				<FormError error={form?.error ?? null} />
				<Button variant="primary" type="submit" class="mt-2 h-9 w-full" {pending}
					>{t('settings.createAndJoin')}</Button
				>
			</form>
		{/if}
	{/if}
</AuthShell>
