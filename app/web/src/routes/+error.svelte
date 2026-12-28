<script lang="ts">
	import { Button } from '@cerulean-works/ui';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import Message from '#lib/components/Message.svelte';
	import { t } from '#lib/i18n/index.ts';

	// Flock's messages start in lower case.
	const message = $derived.by(() => {
		const m = page.error?.message || t('common.somethingWrong');
		return m.charAt(0).toUpperCase() + m.slice(1);
	});
	const next = $derived(page.url.pathname + page.url.search);
</script>

<svelte:head>
	<title>{page.status} · Flock</title>
</svelte:head>

{#snippet code(inner: string)}<code class="rounded-md bg-muted px-1.5 py-0.5 font-mono text-body"
		>{inner}</code
	>{/snippet}

<main class="mx-auto mt-[12vh] max-w-160 px-6">
	<p class="text-body text-muted-foreground">{page.status}</p>
	<h1 class="mt-1 mb-4 text-display">
		{message}
	</h1>
	{#if page.status === 502}
		<p class="mb-6 text-large">
			<Message text={t('shell.startFlock')} cmd={code} {code} />
		</p>
	{/if}
	{#if page.status === 401}
		<Button variant="primary" href="/login?{new URLSearchParams({ next })}" data-sveltekit-reload
			>{t('shell.signIn')}</Button
		>
	{:else}
		<Button variant="outline" href={resolve('/(app)')}>{t('shell.backToHome')}</Button>
	{/if}
</main>
