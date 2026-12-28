<script lang="ts">
	import {
		Button,
		CopyButton,
		DataTable,
		EmptyState,
		Icon,
		hint,
		listKeys,
		toast,
		type DataTableColumn
	} from '@cerulean-works/ui';
	import Message from '#lib/components/Message.svelte';
	import { t } from '#lib/i18n/index.ts';
	import { ORDER, pageKeymap, pagePalette } from '#lib/palette/context.svelte.ts';
	import { untrack } from 'svelte';
	import BarSearch from '#lib/components/BarSearch.svelte';
	import ListPage from '#lib/components/ListPage.svelte';
	import { Selection } from '#lib/selection.svelte.ts';
	import {
		PAGE,
		bucketCall,
		entries,
		nameOf,
		objectHref,
		s3Uri,
		typeLabel,
		type Entry
	} from '#lib/storage.ts';
	import { DATASETS_BUCKET, PROJECTS, datasetsHref } from '#lib/datasets.ts';
	import { RUNS_BUCKET, headerTrail, type Crumb } from '#lib/storage.ts';
	import type { Listing, Presigned, ProjectInfo } from '#lib/types.ts';
	import {
		UploadQueue,
		browserTransport,
		droppedFiles,
		pickedFiles,
		type Picked
	} from '#lib/uploads.svelte.ts';
	import { MODELS_BUCKET, modelsHref } from '#lib/models.ts';
	import { bytes, dateTime, relativeTime } from '#lib/utils.ts';
	import RowMenuItems from '../RowMenuItems.svelte';
	import CreateFolderDialog from './CreateFolderDialog.svelte';
	import DeleteObjectsDialog from './DeleteObjectsDialog.svelte';
	import UploadList from './UploadList.svelte';

	interface Props {
		org: string;
		bucket: string;
		/** The folder shown: empty for the bucket's root, else ending in `/`. */
		prefix: string;
		/** Its first page, from the server. */
		listing: Listing;
		now: number;
		/** The org's projects, to link each `-projects/{id}/` folder to its project (D169). */
		projects?: readonly ProjectInfo[];
		/** The page's title: the bucket's name unless given. */
		title?: string;
		/** The page's breadcrumbs, under the title. */
		crumbs?: Crumb[];
	}

	let {
		org,
		bucket,
		prefix,
		listing,
		now,
		projects = [],
		title = bucket,
		crumbs = []
	}: Props = $props();

	// In `-projects/` of flock-datasets and flock-models each folder is a project's, by its id
	// (D160): it links to that project's Datasets or Models tab.
	const projectFolders = $derived(
		prefix === `${PROJECTS}/` && (bucket === DATASETS_BUCKET || bucket === MODELS_BUCKET)
	);
	const byId = $derived(new Map(projects.map((p) => [String(p.id), p.name])));
	function projectLink(key: string) {
		const name = projectFolders ? byId.get(nameOf(key)) : undefined;
		if (name === undefined) return null;
		const scope = { org, project: name };
		return bucket === MODELS_BUCKET
			? { label: t('storage.modelsOf', { project: name }), href: modelsHref(scope) }
			: { label: t('storage.datasetsOf', { project: name }), href: datasetsHref(scope) };
	}

	/** At a managed bucket's top, `-projects/` (projects' own data, D160) reads as Projects. */
	function shownName(key: string) {
		const managed = bucket === DATASETS_BUCKET || bucket === MODELS_BUCKET;
		return managed && prefix === '' && key === `${PROJECTS}/` ? t('common.projects') : nameOf(key);
	}

	/** flock-models changes only through `flock models push` and the Models tab (D97), and
	 *  flock-runs only through its runs (D324). */
	const readOnly = $derived(bucket === MODELS_BUCKET || bucket === RUNS_BUCKET);

	// The listing: the server's first page, then pages loaded here ("Load more", the filter,
	// a refresh). A new folder starts over from its own first page.
	let folders = $derived(listing.folders);
	let objects = $derived(listing.objects);
	let cursor = $derived(listing.cursor);
	let filter = $derived.by(() => {
		void prefix;
		return '';
	});
	let loading = $state(false);
	let failed = $state<string | null>(null);
	const rows = $derived(entries(folders, objects));
	const keys = $derived(rows.map((r) => r.key));

	let asked = 0; // the latest request, so an older answer can't replace a newer one
	async function load(more = false) {
		const ask = ++asked;
		loading = true;
		failed = null;
		const query: Record<string, string> = { prefix: prefix + filter, limit: String(PAGE) };
		if (more && cursor) query.cursor = cursor;
		try {
			const page = await bucketCall<Listing>(org, bucket, `objects?${new URLSearchParams(query)}`);
			if (ask !== asked) return;
			folders = more ? [...folders, ...page.folders] : page.folders;
			objects = more ? [...objects, ...page.objects] : page.objects;
			cursor = page.cursor;
			if (!more) {
				const shown = new Set(entries(folders, objects).map((r) => r.key));
				selection.drop(selection.chosen.filter((k) => !shown.has(k)));
			}
		} catch (e) {
			if (ask === asked) failed = (e as Error).message;
		} finally {
			if (ask === asked) loading = false;
		}
	}

	let typing: ReturnType<typeof setTimeout> | undefined;
	function filtered() {
		clearTimeout(typing);
		typing = setTimeout(() => load(), 250);
	}

	// Selection: a click toggles a row, a shift-click the range from the last click. A new
	// folder starts with nothing checked. Its rows are given at once, not only from the effect:
	// the header's checkbox stays disabled if its first render finds none.
	const selection = $derived.by(() => {
		void prefix;
		const fresh = new Selection();
		fresh.keys = untrack(() => keys);
		return fresh;
	});
	$effect.pre(() => {
		selection.keys = keys;
	});
	// What the delete dialog acts on: the rows a row's menu was for, kept while it closes.
	let doomed = $state.raw<readonly string[]>([]);
	const doomedKeys = $derived(doomed.filter((k) => !k.endsWith('/')));
	const doomedFolders = $derived(doomed.filter((k) => k.endsWith('/')));
	/** A row's menu label for several rows: files, folders, or both as items. */
	function many(keys: readonly string[]): string | null {
		if (keys.length < 2) return null;
		const folders = keys.filter((k) => k.endsWith('/')).length;
		const n = keys.length;
		if (!folders) return t('storage.fileCount', { n });
		return folders === n ? t('storage.folderCount', { n }) : t('storage.itemCount', { n });
	}

	// Set widths on the right, so going down the tree the size and date stay where they were.
	// Paged by cursor: a header click would sort only the rows read so far.
	const columns: DataTableColumn<Entry>[] = [
		{
			id: 'name',
			label: t('common.name'),
			sortable: false,
			value: (row) => shownName(row.key),
			cell: name,
			hideable: false
		},
		{
			id: 'type',
			label: t('common.type'),
			sortable: false,
			value: (row) => typeLabel(row.key),
			from: 'md'
		},
		{
			id: 'size',
			label: t('common.size'),
			sortable: false,
			value: (row) => (row.kind === 'folder' ? undefined : row.size),
			format: (row) => (row.kind === 'folder' ? '' : bytes(row.size)),
			align: 'end',
			from: 'sm',
			width: 96
		},
		{
			id: 'modified',
			label: t('common.updated'),
			sortable: false,
			value: (row) => (row.kind === 'folder' ? undefined : row.last_modified),
			cell: modified,
			align: 'end',
			from: 'sm',
			width: 112
		}
	];

	// Uploads, and refreshing the listing once they're done.
	const queue = $derived(new UploadQueue(browserTransport(org, bucket), () => load()));
	let picker = $state<HTMLInputElement>();
	let dragging = $state(0);
	function upload(files: Picked[]) {
		queue.add(files.map(({ path, file }) => ({ key: prefix + path, file })));
	}

	async function download(key: string) {
		try {
			const { url } = await bucketCall<Presigned>(org, bucket, 'presign', { method: 'get', key });
			window.location.assign(url!);
		} catch (e) {
			toast.error((e as Error).message);
		}
	}

	let creatingFolder = $state(false);
	// The bar's two actions in ⌘K too, for those who may change the bucket.
	const palette = pagePalette();
	$effect(() => {
		if (readOnly) return;
		return palette.source({
			id: 'objects',
			order: ORDER.page,
			items: () => [
				{
					id: 'new-folder',
					label: t('storage.newFolderMore'),
					group: t('palette.thisPage'),
					keywords: ['new', 'folder', 'create', 'add'],
					icon: 'folder-plus',
					run: () => (creatingFolder = true)
				},
				{
					id: 'upload',
					label: t('storage.uploadFiles'),
					group: t('palette.thisPage'),
					keywords: ['upload', 'files'],
					icon: 'upload',
					run: () => picker?.click()
				}
			]
		});
	});
	let folderButton = $state<HTMLElement | null>(null);
	// The header leads with the org: Storage › bucket › folders, the last the title.
	const header = $derived(headerTrail(crumbs, title));
	let deleting = $state(false);
	// J, K, Enter, X and / on the table's rows; the ? sheet lists them while it shows.
	const keymap = pageKeymap();
</script>

{#snippet actions()}
	<!-- The picker first: the bar's last button ends on the page's right edge. -->
	<input
		bind:this={picker}
		type="file"
		multiple
		hidden
		onchange={(e) => {
			const input = e.currentTarget;
			if (input.files?.length) upload(pickedFiles(input.files));
			input.value = '';
		}}
	/>
	{#if !readOnly}
		<Button
			variant={creatingFolder ? 'quiet-on' : 'quiet'}
			size="bar"
			bind:ref={folderButton}
			onclick={() => (creatingFolder = !creatingFolder)}
			icon="folder-plus"
		>
			<span class="max-sm:sr-only">{t('models.newFolder')}</span>
		</Button>
		<Button variant="quiet" size="bar" onclick={() => picker?.click()} icon="upload">
			<span class="max-sm:sr-only">{t('storage.upload')}</span>
		</Button>
	{/if}
{/snippet}

<!-- The folder's S3 URI to copy, and the search by name prefix: the bar's search, as on Runs. -->
{#snippet controls()}
	<!-- The trail already says where this is; the URI is for copying, named in the hint. -->
	<CopyButton
		text={s3Uri(bucket, prefix)}
		label={t('storage.copyText', { text: s3Uri(bucket, prefix) })}
	/>
	<BarSearch
		bind:value={filter}
		things="objects"
		placeholder={t('storage.searchPrefix')}
		oninput={filtered}
	/>
{/snippet}

<!-- Files dropped anywhere on the listing upload into this folder; folders keep their paths. -->
<ListPage
	title={header.title}
	trail={header.trail}
	org={false}
	{actions}
	{controls}
	class={dragging ? 'outline-2 -outline-offset-4 outline-primary outline-dashed' : undefined}
	aria-label={t('storage.objectsIn', { uri: s3Uri(bucket, prefix) })}
	ondragenter={(e) => {
		if (readOnly || !e.dataTransfer?.types.includes('Files')) return;
		e.preventDefault();
		dragging++;
	}}
	ondragover={(e) => {
		if (!readOnly && e.dataTransfer?.types.includes('Files')) e.preventDefault();
	}}
	ondragleave={() => (dragging = Math.max(0, dragging - 1))}
	ondrop={async (e) => {
		e.preventDefault();
		dragging = 0;
		if (e.dataTransfer && !readOnly) upload(await droppedFiles(e.dataTransfer));
	}}
>
	{#if readOnly || queue.uploads.length}
		<div class="grid gap-3 px-5 pt-4 pb-1">
			{#if readOnly}
				<p class="text-body text-muted-foreground">
					<Message
						text={bucket === RUNS_BUCKET ? t('storage.runsReadOnly') : t('storage.modelsReadOnly')}
					>
						{#snippet code(inner)}<code class="font-mono">{inner}</code>{/snippet}
						{#snippet models(inner)}<a
								class="text-link underline-offset-3 hover:underline"
								href={modelsHref(org)}>{inner}</a
							>{/snippet}
					</Message>
				</p>
			{/if}
			<UploadList {queue} />
		</div>
	{/if}

	<DataTable
		{@attach listKeys({ keymap })}
		class="min-h-0 flex-1"
		{columns}
		{rows}
		key={(row) => row.key}
		href={(row) => objectHref(org, bucket, row.key)}
		rowLabel={(row) => nameOf(row.key)}
		bind:selected={() => [...selection.selected], (keys) => (selection.selected = new Set(keys))}
		label={t('storage.objects')}
		menu={rowMenu}
		hasMenu={(row) => !readOnly || row.kind !== 'folder'}
		empty={failed || loading ? undefined : none}
		footer={failed || rows.length || cursor ? more : undefined}
	>
		{#snippet lead(row)}
			{#if row.kind === 'folder'}<Icon name="folder" />{:else}<Icon name="file" />{/if}
		{/snippet}
	</DataTable>
</ListPage>

{#snippet name(row: Entry)}
	{@const link = row.kind === 'folder' ? projectLink(row.key) : null}
	<span class="flex min-w-0 items-center gap-3">
		<span class="truncate group-hover/row:text-link" {@attach hint(row.key)}>
			{shownName(row.key)}
		</span>
		{#if link}
			<a
				class="min-w-0 truncate text-small text-muted-foreground underline-offset-3 hover:text-link hover:underline"
				href={link.href}>{link.label}</a
			>
		{/if}
	</span>
{/snippet}

<!-- A folder has no size or date of its own. -->
{#snippet modified(row: Entry)}
	{#if row.kind !== 'folder'}
		<span class="text-muted-foreground" {@attach hint(dateTime(row.last_modified))}>
			{relativeTime(row.last_modified, now)}
		</span>
	{/if}
{/snippet}

<!-- A row's menu: the row's, or every row checked when it's one. -->
{#snippet rowMenu(row: Entry)}
	{@const on = selection.targetsFor(row.key)}
	<RowMenuItems
		many={many(on)}
		ondownload={row.kind === 'folder' ? undefined : () => download(row.key)}
		ondelete={readOnly
			? undefined
			: () => {
					doomed = on;
					deleting = true;
				}}
	/>
{/snippet}

{#snippet none()}
	<EmptyState
		compact
		title={filter
			? t('storage.nothingStartsWith', { prefix: filter })
			: readOnly
				? t('storage.emptyFolder')
				: t('storage.emptyFolderUpload')}
	/>
{/snippet}

{#snippet more()}
	<div class="flex items-center gap-3 px-3 pt-4">
		{#if failed}
			<p class="text-body text-destructive" role="alert">{failed}</p>
		{/if}
		<!-- Counted only while there's more to load. -->
		{#if rows.length && cursor}
			<span class="text-body text-muted-foreground tabular-nums">
				{t('storage.entriesSoFar', { n: rows.length })}
			</span>
		{/if}
		{#if cursor}
			<Button variant="outline" size="sm" onclick={() => load(true)} pending={loading}>
				{t('common.loadMore')}
			</Button>
		{/if}
	</div>
{/snippet}

<!-- Escape clears the rows checked (D130), unless a dialog or menu takes it. -->
<svelte:window onkeydown={selection.onkeydown} />

<CreateFolderDialog
	bind:open={creatingFolder}
	anchor={folderButton}
	{org}
	{bucket}
	{prefix}
	oncreated={() => load()}
/>
<DeleteObjectsDialog
	bind:open={deleting}
	{org}
	{bucket}
	keys={doomedKeys}
	prefixes={doomedFolders}
	ondeleted={() => {
		selection.clear();
		load();
	}}
/>
