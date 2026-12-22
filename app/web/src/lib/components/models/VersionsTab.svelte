<script lang="ts">
	import {
		Button,
		Chip,
		DataTable,
		DropdownMenu,
		hint,
		listKeys,
		type DataTableColumn
	} from '@cerulean-works/ui';
	import { pageKeymap } from '#lib/palette/context.svelte.ts';
	import type { Scope } from '#lib/scope.ts';
	import FootprintsIcon from '@lucide/svelte/icons/footprints';
	import type { ResolvedPathname } from '$app/types';
	import { DialogSubject } from '#lib/data/dialog-subject.svelte.ts';
	import { modelApi, modelCall, runPathHref, sortTags } from '#lib/models.ts';
	import type { ModelInfo, ModelVersion, ModelVersionsPage } from '#lib/types.ts';
	import { bytes, dateTime, relativeTime } from '#lib/utils.ts';
	import DeleteVersionDialog from './DeleteVersionDialog.svelte';
	import MakePrimaryDialog from './MakePrimaryDialog.svelte';
	import RemoveTagDialog from './RemoveTagDialog.svelte';
	import TagDialog from './TagDialog.svelte';
	import { openMenuTrigger } from '../AnchoredForm.svelte';
	import Skeleton from '#lib/components/Skeleton.svelte';

	interface Props {
		scope: Scope;
		info: ModelInfo;
		/** The version the page shows, null while there is none. */
		shown: number | null;
		/** The page's URL at another `?version=`. */
		versionHref: (version: string | null) => ResolvedPathname;
		/** Called after a version, a tag or the primary changed. */
		onchange?: () => unknown;
		now: number;
	}

	let { scope, info, shown, versionHref, onchange, now }: Props = $props();

	// Paged by cursor: a header click would sort only the rows read so far.
	const columns: DataTableColumn<ModelVersion>[] = [
		{
			id: 'version',
			label: 'Version',
			sortable: false,
			value: (v) => v.number,
			cell: number,
			hideable: false
		},
		{ id: 'tags', label: 'Tags', sortable: false, cell: tags },
		{ id: 'run', label: 'Run', sortable: false, value: (v) => v.run, cell: run, from: 'md' },
		{
			id: 'size',
			label: 'Size',
			sortable: false,
			value: (v) => v.total_bytes,
			format: (v) => bytes(v.total_bytes),
			align: 'end',
			from: 'sm'
		},
		{
			id: 'pushed',
			label: 'Updated',
			sortable: false,
			value: (v) => v.created_at,
			cell: pushed,
			align: 'end'
		}
	];
	const name = $derived(info.name);

	// Newest first, 100 a page.
	let versions = $state<ModelVersion[]>([]);
	let cursor = $state<number | null>(null);
	let loaded = $state(false);
	let loading = $state(false);
	let failed = $state<string | null>(null);

	async function load(more = false) {
		loading = true;
		failed = null;
		try {
			const page = await modelCall<ModelVersionsPage>(
				modelApi(scope, name, 'versions', { before: more ? cursor : null })
			);
			versions = more ? [...versions, ...page.versions] : page.versions;
			cursor = page.cursor;
			loaded = true;
		} catch (e) {
			failed = (e as Error).message;
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		void name;
		void load();
	});

	function changed() {
		void load();
		void onchange?.();
	}

	const tagging = new DialogSubject<number>();
	let tagAnchor = $state<HTMLElement | null>(null);
	const removing = new DialogSubject<{ tag: string; version: number }>();
	// The primary is kept from when the dialog opened: the page reads it again after the change.
	const promoting = new DialogSubject<{ number: number; current: number | null }>();
	const deleting = new DialogSubject<ModelVersion>();
	// J, K, Enter, X and / on the table's rows; the ? sheet lists them while it shows.
	const keymap = pageKeymap();
</script>

<!-- The version the page shows is marked current, for screen readers, on its number. -->
{#snippet number(v: ModelVersion)}
	<span class="whitespace-nowrap">
		<span
			class={['tabular-nums', v.number === shown && 'font-medium']}
			aria-current={v.number === shown ? 'true' : undefined}>v{v.number}</span
		>
		{#if v.primary}<span class="ml-1.5 text-small text-muted-foreground">Primary</span>{/if}
	</span>
{/snippet}

{#snippet tags(v: ModelVersion)}
	{#if v.tags.length}
		<ul class="flex min-w-0 gap-1" aria-label="Tags of version {v.number}">
			{#each sortTags(v.tags) as tag (tag)}
				<li class="flex min-w-0">
					<Chip label={tag} dot />
				</li>
			{/each}
		</ul>
	{/if}
{/snippet}

{#snippet run(v: ModelVersion)}
	{@const runHref = v.run ? runPathHref(v.run) : null}
	<span class="flex items-center gap-2.5 whitespace-nowrap text-muted-foreground">
		{#if v.run}
			{#if runHref}
				<a class="text-link underline-offset-3 hover:underline" href={runHref}
					>{v.run.split('/').at(-1)}</a
				>
			{:else}
				{v.run}
			{/if}
		{/if}
		{#if v.step !== null}
			<span class="inline-flex items-center gap-1 tabular-nums">
				<!-- Not in the library's icon set. -->
				<FootprintsIcon size={14} strokeWidth={1.75} class="text-faint" aria-hidden="true" />
				step {v.step.toLocaleString('en-US')}
			</span>
		{/if}
	</span>
{/snippet}

{#snippet pushed(v: ModelVersion)}
	<span class="whitespace-nowrap text-muted-foreground" {@attach hint(dateTime(v.created_at))}
		>{v.created_by ? `${v.created_by.name}, ` : ''}{relativeTime(v.created_at, now)}</span
	>
{/snippet}

{#snippet menu(v: ModelVersion)}
	<DropdownMenu.Item href={versionHref(String(v.number))} icon="eye">View</DropdownMenu.Item>
	<DropdownMenu.Item
		disabled={v.primary}
		onSelect={() => promoting.show({ number: v.number, current: info.primary })}
		icon="star"
	>
		Make primary
	</DropdownMenu.Item>
	<DropdownMenu.Item
		onSelect={() => {
			tagAnchor = openMenuTrigger();
			tagging.show(v.number);
		}}
		icon="tag"
	>
		Add tag…
	</DropdownMenu.Item>
	<!-- Removing a tag breaks code that loads by it: here, not as an x on every chip. -->
	{#each sortTags(v.tags) as tag (tag)}
		<DropdownMenu.Item onSelect={() => removing.show({ tag, version: v.number })} icon="tag">
			Remove tag {tag}…
		</DropdownMenu.Item>
	{/each}
	<DropdownMenu.Separator />
	<DropdownMenu.Item variant="destructive" onSelect={() => deleting.show(v)} icon="trash">
		Delete…
	</DropdownMenu.Item>
{/snippet}

{#snippet more()}
	<div class="flex items-center gap-3 px-3 pt-4">
		{#if failed}<p class="text-body text-destructive" role="alert">{failed}</p>{/if}
		{#if cursor !== null}
			<Button variant="quiet" size="bar" onclick={() => load(true)} pending={loading}
				>Load more</Button
			>
		{/if}
	</div>
{/snippet}

{#if failed && !loaded}
	<p class="px-5 pt-5 text-body text-destructive" role="alert">{failed}</p>
{:else if !loaded}
	<div class="px-5 pt-5"><Skeleton /></div>
{:else if !versions.length}
	<p class="px-5 pt-5 text-body text-muted-foreground">No versions yet.</p>
{:else}
	<!-- Each row opens its version. -->
	<DataTable
		{@attach listKeys({ keymap })}
		{columns}
		rows={versions}
		key={(v) => String(v.number)}
		href={(v) => versionHref(String(v.number))}
		rowLabel={(v) => `Version ${v.number}`}
		{menu}
		footer={failed || cursor !== null ? more : undefined}
		label="Versions"
	/>
{/if}

<MakePrimaryDialog
	bind:open={promoting.open}
	{scope}
	{name}
	number={promoting.value?.number ?? 0}
	current={promoting.value?.current ?? null}
	onchanged={changed}
/>
<TagDialog
	bind:open={tagging.open}
	anchor={tagAnchor}
	{scope}
	{name}
	version={tagging.value ?? 0}
	ontagged={changed}
/>
<RemoveTagDialog
	bind:open={removing.open}
	{scope}
	{name}
	tag={removing.value?.tag ?? ''}
	version={removing.value?.version ?? 0}
	onremoved={changed}
/>
<DeleteVersionDialog
	bind:open={deleting.open}
	{scope}
	version={deleting.value}
	shown={deleting.value?.number === shown}
	ondeleted={changed}
/>
