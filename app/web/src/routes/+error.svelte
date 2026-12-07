<script lang="ts">
	import { Button } from '@cerulean-works/ui';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';

	// Flock's messages start in lower case.
	const message = $derived.by(() => {
		const m = page.error?.message || 'Something went wrong';
		return m.charAt(0).toUpperCase() + m.slice(1);
	});
	const next = $derived(page.url.pathname + page.url.search);
</script>

<svelte:head>
	<title>{page.status} · Flock</title>
</svelte:head>

<main class="mx-auto mt-[12vh] max-w-160 px-6">
	<p class="text-body text-muted-foreground">{page.status}</p>
	<h1 class="mt-1 mb-4 text-display leading-tight tracking-[-0.025em]">
		{message}
	</h1>
	{#if page.status === 502}
		<p class="mb-6 text-large leading-[1.45]">
			Start Flock with
			<code class="rounded-md bg-muted px-1.5 py-0.5 font-mono text-body"
				>docker compose up -d --build</code
			>
			in <code class="rounded-md bg-muted px-1.5 py-0.5 font-mono text-body">app</code>, or set
			<code class="rounded-md bg-muted px-1.5 py-0.5 font-mono text-body">FLOCK_API_URL</code>.
		</p>
	{/if}
	{#if page.status === 401}
		<Button variant="primary" href="/login?{new URLSearchParams({ next })}" data-sveltekit-reload
			>Sign in</Button
		>
	{:else}
		<Button variant="outline" href={resolve('/(app)')}>Back to home</Button>
	{/if}
</main>
