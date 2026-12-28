<script lang="ts">
	import {
		DataTable,
		DropdownMenu,
		EmptyState,
		Icon,
		hint,
		listKeys,
		type DataTableColumn
	} from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { pageKeymap } from '#lib/palette/context.svelte.ts';
	import BucketHistory from '#lib/components/storage/BucketHistory.svelte';
	import ConnectDialog from '#lib/components/storage/ConnectDialog.svelte';
	import CreateBucket from '#lib/components/storage/CreateBucket.svelte';
	import DeleteBucketDialog from '#lib/components/storage/DeleteBucketDialog.svelte';
	import { datasetsHref } from '#lib/datasets.ts';
	import { modelsHref } from '#lib/models.ts';
	import { objectHref } from '#lib/storage.ts';
	import { dateTime, relativeTime } from '#lib/utils.ts';
	import ListPage from '#lib/components/ListPage.svelte';
	import type { Bucket, ManagedKind } from '#lib/types.ts';
	import type { PageProps } from './$types';

	let { data, params }: PageProps = $props();

	const admin = $derived(data.shell.access === 'admin');
	const live = $derived(data.buckets.filter((b) => b.deleted_at === undefined));

	const managedHints: Record<ManagedKind, string> = $derived({
		datasets: t('storage.managedDatasets'),
		models: t('storage.managedModels'),
		runs: t('storage.managedRuns')
	});

	// Narrower windows drop who made a bucket, then when.
	const columns: DataTableColumn<Bucket>[] = [
		{ id: 'name', label: t('common.name'), value: (b) => b.name, cell: name, hideable: false },
		{
			id: 'by',
			label: t('storage.createdBy'),
			value: (b) => (b.managed ? 'Flock' : (b.created_by?.name ?? t('storage.removedUser'))),
			cell: by,
			from: 'md'
		},
		{
			id: 'created',
			label: t('common.created'),
			value: (b) => b.created_at,
			cell: created,
			align: 'end',
			from: 'sm'
		}
	];

	let history = $state<string | null>(null);
	let deleting = $state<string | null>(null);
	// J, K, Enter, X and / on the table's rows; the ? sheet lists them while it shows.
	const keymap = pageKeymap();
</script>

<svelte:head>
	<title>{t('common.storage')} · {data.shell.orgName}</title>
</svelte:head>

{#snippet actions()}
	<ConnectDialog
		org={params.org}
		endpoint={data.s3.endpoint}
		region={data.s3.region}
		bucket={live.find((b) => !b.managed)?.name ?? live[0]?.name ?? 'my-bucket'}
	/>
	<CreateBucket nameLimit={data.nameLimit} />
{/snippet}

<ListPage title={t('common.storage')} org={false} {actions}>
	<!-- Each live bucket's row opens it; one being deleted has nothing to open. -->
	<DataTable
		{@attach listKeys({ keymap })}
		class="min-h-0 flex-1"
		{columns}
		rows={data.buckets}
		key={(b) => `${b.name}:${b.deleted_at ?? ''}`}
		href={(b) => (b.deleted_at === undefined ? objectHref(params.org, b.name) : undefined)}
		rowLabel={(b) => b.name}
		label={t('storage.buckets')}
		{empty}
		{menu}
		hasMenu={(b) => b.deleted_at === undefined}
	>
		{#snippet lead(bucket)}<Icon
				name="hard-drive"
				class={bucket.deleted_at === undefined ? undefined : 'text-faint'}
			/>{/snippet}
	</DataTable>
</ListPage>

{#snippet name(bucket: Bucket)}
	{#if bucket.deleted_at !== undefined}
		<span
			class="flex min-w-0 items-center gap-2 text-faint"
			{@attach hint(t('storage.beingEmptied'))}
		>
			<span class="truncate font-mono text-body">{bucket.name}</span>
			<span class="flex-none text-small">{t('storage.beingDeleted')}</span>
		</span>
	{:else}
		<span class="flex min-w-0 items-center gap-2">
			<span class="truncate font-mono text-body group-hover/row:text-link">{bucket.name}</span>
			{#if bucket.managed}
				<span class="text-small text-muted-foreground" {@attach hint(managedHints[bucket.managed])}>
					{t('storage.managed')}
				</span>
			{/if}
		</span>
	{/if}
{/snippet}

{#snippet by(bucket: Bucket)}
	<span
		class={['truncate', bucket.deleted_at === undefined ? 'text-muted-foreground' : 'text-faint']}
	>
		{bucket.managed ? 'Flock' : (bucket.created_by?.name ?? t('storage.removedUser'))}
	</span>
{/snippet}

{#snippet created(bucket: Bucket)}
	<span
		class={['truncate', bucket.deleted_at === undefined ? 'text-muted-foreground' : 'text-faint']}
		{@attach hint(dateTime(bucket.created_at))}
	>
		{relativeTime(bucket.created_at, data.now)}
	</span>
{/snippet}

{#snippet empty()}<EmptyState compact title={t('storage.noBuckets')} />{/snippet}

{#snippet menu(bucket: Bucket)}
	{#if bucket.managed === 'datasets'}
		<DropdownMenu.Item href={datasetsHref(params.org)} icon="database"
			>{t('storage.openInDatasets')}</DropdownMenu.Item
		>
	{:else if bucket.managed === 'models'}
		<DropdownMenu.Item href={modelsHref(params.org)} icon="box"
			>{t('storage.openInModels')}</DropdownMenu.Item
		>
	{/if}
	<DropdownMenu.Item onSelect={() => (history = bucket.name)} icon="rotate-ccw-clock">
		{t('storage.history')}
	</DropdownMenu.Item>
	{#if admin && !bucket.managed}
		<DropdownMenu.Separator />
		<DropdownMenu.Item variant="destructive" onSelect={() => (deleting = bucket.name)} icon="trash">
			{t('storage.deleteBucketMore')}
		</DropdownMenu.Item>
	{/if}
{/snippet}

<BucketHistory
	bind:open={() => history !== null, (o) => (history = o ? history : null)}
	org={params.org}
	bucket={history ?? ''}
/>
{#if admin}
	<DeleteBucketDialog
		bind:open={() => deleting !== null, (o) => (deleting = o ? deleting : null)}
		bucket={deleting ?? ''}
	/>
{/if}
