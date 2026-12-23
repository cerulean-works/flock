<script lang="ts">
	import ObjectBrowser from '#lib/components/storage/ObjectBrowser.svelte';
	import ObjectView from '#lib/components/storage/ObjectView.svelte';
	import { t } from '#lib/i18n/index.ts';
	import { crumbs as crumbsFor, headerTrail, nameOf } from '#lib/storage.ts';
	import type { PageProps } from './$types';

	let { data, params }: PageProps = $props();

	// Storage › bucket › folders…: the org's crumb is the same page as Storage's, so it's left out.
	const trail = $derived(
		crumbsFor(params.org, data.shell.orgName ?? params.org, params.bucket, data.key).filter(
			(_, i) => i !== 1
		)
	);
	const header = $derived(headerTrail(trail, params.bucket));
</script>

<svelte:head>
	<title
		>{data.key ? nameOf(data.key) : params.bucket} · {t('common.storage')} · {data.shell
			.orgName}</title
	>
</svelte:head>

{#if data.kind === 'folder'}
	<ObjectBrowser
		org={params.org}
		bucket={params.bucket}
		prefix={data.key}
		listing={data.listing}
		now={data.now}
		projects={data.shell.projects}
		title={params.bucket}
		crumbs={trail}
	/>
{:else}
	<ObjectView org={params.org} bucket={params.bucket} object={data.object} trail={header.trail} />
{/if}
