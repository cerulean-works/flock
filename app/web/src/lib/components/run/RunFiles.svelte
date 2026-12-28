<script lang="ts">
	import {
		DataTable,
		EmptyState,
		Icon,
		hint,
		listKeys,
		type DataTableColumn
	} from '@cerulean-works/ui';
	import { pageKeymap } from '#lib/palette/context.svelte.ts';
	import { onMount } from 'svelte';
	import type { ResolvedPathname } from '$app/types';
	import { t } from '#lib/i18n/index.ts';
	import type { RunFile } from '#lib/types.ts';
	import { bytes, dateTime, relativeTime } from '#lib/utils.ts';
	import Skeleton from '#lib/components/Skeleton.svelte';

	interface Props {
		/** `/api/projects/…/runs/{run}/files` */
		url: string;
		now: number;
	}

	let { url, now }: Props = $props();

	let files = $state.raw<RunFile[] | null>(null);
	let failed = $state(false);

	onMount(() => {
		fetch(url)
			.then((res) => (res.ok ? res.json() : Promise.reject(new Error(res.statusText))))
			.then((body: { files: RunFile[] }) => {
				files = body.files.toSorted((a, b) => a.name.localeCompare(b.name));
			})
			.catch(() => (failed = true));
	});

	// A file of the dashboard's API, not a page.
	const fileUrl = (name: string) =>
		`${url}/${name.split('/').map(encodeURIComponent).join('/')}` as ResolvedPathname;

	const columns: DataTableColumn<RunFile>[] = [
		{ id: 'name', label: t('common.name'), value: (f) => f.name, cell: name, hideable: false },
		{
			id: 'size',
			label: t('common.size'),
			value: (f) => f.size,
			format: (f) => bytes(f.size),
			align: 'end'
		},
		{
			id: 'updated',
			label: t('common.updated'),
			value: (f) => f.updated_at,
			cell: updated,
			align: 'end',
			from: 'sm'
		}
	];
	// J, K, Enter, X and / on the table's rows; the ? sheet lists them while it shows.
	const keymap = pageKeymap();
</script>

{#snippet name(f: RunFile)}
	<span class="truncate font-mono text-small" {@attach hint(f.name)}>{f.name}</span>
{/snippet}

{#snippet updated(f: RunFile)}
	<span class="text-muted-foreground" {@attach hint(dateTime(f.updated_at))}
		>{relativeTime(f.updated_at, now)}</span
	>
{/snippet}

{#snippet lead()}<Icon name="file" />{/snippet}

<!--
	Each row links to its file, opened in a new tab: plain text and images open there; anything
	else downloads. A file of the API, not a page, so the router stays out.
-->
<div class="@container absolute inset-0 overflow-y-auto pb-16">
	{#if failed}
		<EmptyState tone="error" title={t('run.filesFailed')} />
	{:else if !files}
		<Skeleton count={8} />
	{:else if !files.length}
		<EmptyState title={t('run.noFiles')} />
	{:else}
		<DataTable
			{@attach listKeys({ keymap })}
			{columns}
			rows={files}
			key={(f) => f.name}
			href={(f) => fileUrl(f.name)}
			onrowclick={(f, e) => {
				e.preventDefault();
				window.open(fileUrl(f.name), '_blank', 'noopener');
			}}
			{lead}
			dense
			label={t('common.files')}
		/>
	{/if}
</div>
