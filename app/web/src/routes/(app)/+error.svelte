<script lang="ts">
	import { Button, EmptyState, PageHeader } from '@cerulean-works/ui';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { TABS, missingHeading, missingTrail } from '#lib/not-found.ts';
	import { headerTrail } from '#lib/storage.ts';
	import { trailTo } from '#lib/trail.ts';

	// A 404 says what kind of thing isn't there, one way ("No folder at this address").
	const message = $derived.by(() => {
		if (page.status === 404) return missingHeading(page.error?.message);
		const m = page.error?.message || 'Something went wrong';
		return m.charAt(0).toUpperCase() + m.slice(1);
	});
	// The header: the trail up to the last part of the address that exists, which is also the
	// way on beside Home. The org leads it where the page's own header would (not on Datasets,
	// Models and Storage) and only when it's real; the project too.
	const shell = $derived(page.data.shell);
	const first = $derived(page.url.pathname.split('/').filter(Boolean)[0] ?? '');
	const realOrg = $derived(!!shell?.org && (page.params.entity ?? page.params.org) === shell.org);
	const withOrg = $derived(realOrg && !(first in TABS) && first !== 'account' && first !== 'admin');
	const realProject = $derived(
		page.params.project &&
			shell?.projects?.some((p: { name: string }) => p.name === page.params.project)
			? page.params.project
			: null
	);
	const trail = $derived(missingTrail(page.url.pathname) ?? []);
	const header = $derived(
		headerTrail(trail, realProject ?? (withOrg ? (shell?.orgName ?? 'Not found') : 'Not found'))
	);
	const parent = $derived(trail.at(-1) ?? null);
	const next = $derived(page.url.pathname + page.url.search);
</script>

<svelte:head>
	<title>{page.error?.noS3 ? 'Storage' : page.status} · Flock</title>
</svelte:head>

<!-- A page that failed, inside the shell so the way on stays at hand (E4). -->
<div class="flex min-h-0 flex-1 flex-col">
	{#if page.error?.noS3}
		<EmptyState
			tone="error"
			title="Storage isn’t set up on this server"
			description="Datasets, Models and Storage keep their files in S3. Point Flock at a bucket store with FLOCK_S3_UPSTREAM_ENDPOINT to use them."
		/>
	{:else}
		<PageHeader
			title={header.title}
			breadcrumbs={trailTo(header.title, {
				steps: header.trail,
				org: withOrg,
				project: realProject && realProject !== header.title ? realProject : null
			})}
		/>
		<!-- The header's title is the page's heading. -->
		<EmptyState
			tone={page.status === 404 || page.status === 401 ? 'muted' : 'error'}
			class="pt-[12vh]"
			title={message}
			description={page.status === 502
				? 'Start Flock with docker compose up -d --build in app, or set FLOCK_API_URL.'
				: page.status === 404
					? 'It may have moved, or it isn’t yours to see.'
					: `Error ${page.status}.`}
		>
			{#snippet actions()}
				{#if page.status === 401}
					<Button size="sm" href="/login?{new URLSearchParams({ next })}" data-sveltekit-reload>
						Sign in
					</Button>
				{:else}
					{#if parent}
						<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- this address's parent -->
						<Button size="sm" href={parent.href}>Open {parent.label}</Button>
					{/if}
					<Button size="sm" href={resolve('/(app)')}>Go home</Button>
				{/if}
			{/snippet}
		</EmptyState>
	{/if}
</div>
