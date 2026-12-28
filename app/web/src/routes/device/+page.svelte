<script lang="ts">
	import { Button, FormError, Input, Label, hint } from '@cerulean-works/ui';
	import { enhance, type SubmitFunction } from '$app/forms';
	import AuthShell from '#lib/components/AuthShell.svelte';
	import Message from '#lib/components/Message.svelte';
	import { t } from '#lib/i18n/index.ts';
	import { dateTime, relativeTime } from '#lib/utils.ts';
	import type { PageProps } from './$types';

	let { data, form }: PageProps = $props();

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
	<title>{t('settings.pageTitle', { title: t('settings.deviceTitle') })}</title>
</svelte:head>

<AuthShell
	title={data.step === 'done'
		? data.approved
			? t('settings.deviceDone')
			: t('settings.deviceDenied')
		: data.step === 'confirm'
			? data.request.hostname
				? t('settings.authorizeMachine', { name: data.request.hostname })
				: t('settings.authorizeThis')
			: t('settings.deviceTitle')}
>
	{#if data.step === 'confirm'}
		{@const request = data.request}
		<dl class="mt-7 grid grid-cols-[auto_minmax(0,1fr)] gap-x-6 gap-y-2 text-body">
			<dt class="text-muted-foreground">{t('settings.code')}</dt>
			<dd class="font-mono">{request.user_code}</dd>
			<dt class="text-muted-foreground">{t('settings.machine')}</dt>
			<dd class="truncate">{request.hostname || t('settings.unnamed')}</dd>
			{#if request.platform}
				<dt class="text-muted-foreground">{t('settings.platform')}</dt>
				<dd class="truncate">{request.platform}</dd>
			{/if}
			{#if request.ip}
				<dt class="text-muted-foreground">{t('settings.ipAddress')}</dt>
				<dd class="font-mono">{request.ip}</dd>
			{/if}
			<dt class="text-muted-foreground">{t('settings.askedAt')}</dt>
			<dd {@attach hint(dateTime(request.created_at))}>
				{relativeTime(request.created_at, data.now)}
			</dd>
			{#if data.user}
				<dt class="text-muted-foreground">{t('settings.account')}</dt>
				<dd class="truncate">
					{data.user.name} <span class="ml-1 text-muted-foreground">{data.user.email}</span>
				</dd>
			{/if}
		</dl>

		<p class="mt-6 rounded-lg bg-muted px-3 py-2 text-body leading-relaxed text-muted-foreground">
			<Message text={t('settings.authorizeNote')}>
				{#snippet code(inner)}<code class="font-mono text-foreground">{inner}</code>{/snippet}
			</Message>
		</p>

		<form method="POST" class="mt-6 grid gap-3" use:enhance={submitting}>
			<input type="hidden" name="code" value={request.user_code} />
			<FormError error={form?.error ?? null} />
			<Button
				variant="primary"
				type="submit"
				name="approve"
				value="true"
				class="h-9 w-full"
				disabled={pending}
			>
				{t('settings.authorize')}
			</Button>
			<Button
				type="submit"
				name="approve"
				value="false"
				variant="outline"
				class="h-9 w-full"
				disabled={pending}
			>
				{t('common.cancel')}
			</Button>
		</form>
	{:else if data.step !== 'done'}
		<form method="GET" class="mt-7 grid gap-3">
			<div class="grid gap-1.5">
				<Label for="code" class="text-body">
					<Message text={t('settings.codeFrom')}>
						{#snippet code(inner)}<code class="font-mono">{inner}</code>{/snippet}
					</Message>
				</Label>
				<Input
					id="code"
					name="code"
					value={data.code}
					placeholder="WDJB-MJHT"
					autocomplete="off"
					autocapitalize="characters"
					spellcheck={false}
					class="h-9 font-mono tracking-widest uppercase placeholder:tracking-widest"
					required
				/>
			</div>
			<FormError error={data.error ?? form?.error ?? null} />
			<Button variant="primary" type="submit" class="mt-2 h-9 w-full"
				>{t('settings.continue')}</Button
			>
		</form>
	{/if}
</AuthShell>
