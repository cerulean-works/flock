<script lang="ts">
	import { Button, Icon, hint } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { SchemaField } from '#lib/types.ts';
	import Self from './SchemaField.svelte';

	let { field, depth = 0 }: { field: SchemaField; depth?: number } = $props();

	let open = $state(false);
	const meta = $derived(Object.entries(field.metadata).sort(([a], [b]) => a.localeCompare(b)));
</script>

<!-- A row of the Schema tab's tree: structs and lists open onto their children. -->
<li class={['border-b border-divider', depth > 0 && 'last:border-b-0']}>
	<div
		class="grid min-h-9 grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)_5rem] items-start gap-5 px-5 py-1.5 text-body leading-6 hover:bg-muted"
	>
		<!-- Names start at the edge; a struct's chevron follows its name. -->
		<span class="flex min-w-0 items-center" style:padding-left="{depth * 1.25}rem">
			<span class="truncate" {@attach hint(field.name)}>{field.name}</span>
			{#if field.children.length}
				<Button
					variant="ghost"
					size="icon-xs"
					class="ml-1 size-5 flex-none text-muted-foreground"
					aria-expanded={open}
					aria-label={open
						? t('datasets.hideFields', { name: field.name })
						: t('datasets.showFields', { name: field.name })}
					onclick={() => (open = !open)}
				>
					<Icon name="chevron-right" size="sm" class={open ? 'rotate-90' : undefined} />
				</Button>
			{/if}
		</span>
		<!-- The field's own metadata sits under its type, as part of the same row. -->
		<div class="min-w-0">
			<span class="font-mono text-small break-all text-muted-foreground">{field.type}</span>
			{#if meta.length}
				<dl
					class="mt-1 flex flex-wrap gap-1"
					aria-label={t('datasets.metadataOf', { name: field.name })}
				>
					{#each meta as [key, value] (key)}
						<div
							class="inline-flex max-w-full min-w-0 items-baseline gap-1.5 rounded-sm bg-card px-1.5 font-mono text-micro leading-5"
						>
							<dt class="text-faint">{key}</dt>
							<dd class="min-w-0 truncate" {@attach hint(value)}>{value}</dd>
						</div>
					{/each}
				</dl>
			{/if}
		</div>
		<span class="text-muted-foreground"
			>{field.nullable ? t('datasets.fieldNullable') : t('datasets.fieldRequired')}</span
		>
	</div>
	{#if open}
		<ul class="border-t border-divider">
			{#each field.children as child (child.name)}
				<Self field={child} depth={depth + 1} />
			{/each}
		</ul>
	{/if}
</li>
