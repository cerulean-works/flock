<script lang="ts">
	import type { DatasetInfo } from '#lib/types.ts';
	import { t } from '#lib/i18n/index.ts';
	import SchemaField from './SchemaField.svelte';

	let { info }: { info: DatasetInfo } = $props();

	/** Schema metadata values longer than this are cut, and open on a click. */
	const CUT = 200;
	const metadata = $derived(Object.entries(info.metadata));
</script>

<!-- The columns as a tree, the dataset's details and its schema metadata (D91). -->
<div class="grid gap-8">
	<!-- The list tables' look (Gate 2): 12px muted labels, rows and rules to the page's edges. -->
	<section aria-label={t('common.columns')}>
		<div
			class="sticky top-0 z-1 grid h-9 grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)_5rem] items-center gap-5 border-b border-divider bg-background px-5 text-small font-medium text-muted-foreground"
		>
			<span>{t('datasets.column')}</span>
			<span>{t('common.type')}</span>
			<span>{t('datasets.nulls')}</span>
		</div>
		<ul>
			{#each info.schema as field (field.name)}
				<SchemaField {field} />
			{/each}
		</ul>
	</section>

	<section class="px-5" aria-label={t('datasets.details')}>
		<dl class="grid grid-cols-[auto_1fr] items-baseline gap-x-6 gap-y-1 text-body">
			<dt class="text-muted-foreground">{t('datasets.storageVersion')}</dt>
			<dd class="font-mono text-small">{info.details.data_storage_version}</dd>
			<dt class="text-muted-foreground">{t('datasets.stableRowIds')}</dt>
			<dd>{info.details.stable_row_ids ? t('datasets.on') : t('datasets.off')}</dd>
			<dt class="text-muted-foreground">{t('datasets.fragments')}</dt>
			<dd class="tabular-nums">{info.details.fragments.toLocaleString('en-US')}</dd>
		</dl>
		{#if info.details.indices.length}
			<table class="mt-4 w-full border-collapse text-body" aria-label={t('datasets.indices')}>
				<thead>
					<tr class="h-8 border-b text-left text-small text-muted-foreground">
						<th class="px-2 font-medium">{t('common.name')}</th>
						<th class="px-2 font-medium">{t('common.type')}</th>
						<th class="px-2 font-medium">{t('common.columns')}</th>
					</tr>
				</thead>
				<tbody>
					{#each info.details.indices as index (index.name)}
						<tr class="h-8 border-b border-divider">
							<td class="px-2 font-mono text-small">{index.name}</td>
							<td class="px-2">{index.type}</td>
							<td class="px-2 font-mono text-small">{index.columns.join(', ')}</td>
						</tr>
					{/each}
				</tbody>
			</table>
		{:else}
			<p class="mt-4 text-body text-muted-foreground">{t('datasets.noIndices')}</p>
		{/if}
	</section>

	<section class="px-5" aria-label={t('datasets.schemaMetadata')}>
		{#if metadata.length}
			<dl class="grid gap-2 text-body">
				{#each metadata as [key, value] (key)}
					<div class="grid gap-0.5">
						<dt class="font-mono text-small text-muted-foreground">{key}</dt>
						<dd class="min-w-0 font-mono text-small break-all">
							{#if value.length > CUT}
								<details>
									<summary class="cursor-pointer">
										{value.slice(0, CUT)}… <span class="text-link">{t('datasets.showAll')}</span>
									</summary>
									<pre class="mt-1 whitespace-pre-wrap">{value}</pre>
								</details>
							{:else}
								{value}
							{/if}
						</dd>
					</div>
				{/each}
			</dl>
		{:else}
			<p class="text-body text-muted-foreground">{t('datasets.noMetadata')}</p>
		{/if}
	</section>
</div>
