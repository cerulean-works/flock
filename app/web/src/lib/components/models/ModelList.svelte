<script lang="ts">
	import { Button, EmptyState, Icon, hint } from '@cerulean-works/ui';
	import { untrack } from 'svelte';
	import { invalidateAll } from '$app/navigation';
	import Message from '#lib/components/Message.svelte';
	import { t } from '#lib/i18n/index.ts';
	import { folderApi, modelCall, modelsHref, pushSnippet } from '#lib/models.ts';
	import { nameOf, parentOf } from '#lib/datasets.ts';
	import type { Scope } from '#lib/scope.ts';
	import { modelSnippet } from '#lib/snippets.ts';
	import type { Selection } from '#lib/selection.svelte.ts';
	import type { ModelEntry, ModelFolder, ModelMove } from '#lib/types.ts';
	import { bytes, dateTime, relativeTime } from '#lib/utils.ts';
	import CodeSample from '../CodeSample.svelte';
	import DataTable, { type Column, ROW_LINK } from '../DataTable.svelte';
	import RowMenuItems from '../RowMenuItems.svelte';
	import DeleteModelDialog from './DeleteModelDialog.svelte';
	import DeleteModelsDialog from './DeleteModelsDialog.svelte';
	import FolderDialog from './FolderDialog.svelte';
	import { openMenuTrigger } from '../AnchoredForm.svelte';
	import MoveModelsDialog from './MoveModelsDialog.svelte';
	import RenameModelDialog from './RenameModelDialog.svelte';

	// Folders have no versions or update time: their count of models goes under Size.
	const COLUMNS: Column[] = [
		{ id: 'name', label: t('common.name') },
		{ id: 'latest', label: t('models.latest'), size: 'fit', from: 'sm' },
		{ id: 'primary', label: t('models.primary'), size: 'fit' },
		{ id: 'size', label: t('common.size'), from: 'sm', align: 'end' },
		{ id: 'updated', label: t('common.updated'), align: 'end' }
	];

	interface Props {
		scope: Scope;
		/** The folder shown: empty for the scope's root (D158). */
		path: string;
		/** Its first page, from the server. */
		folder: ModelFolder;
		now: number;
		/**
		 * Models checked, for members and admins (D130), whose rows also get a menu (D133). The
		 * page shows the selection bar, whose Move and Delete open this list's dialogs. Folders
		 * aren't checked: they're only where models are.
		 */
		selection?: Selection;
		/** The org's projects, for the Move dialog's scope picker (D166). */
		projects?: readonly string[];
	}

	let { scope, path, folder, now, selection, projects = [] }: Props = $props();

	// The server's first page, then pages loaded here with "Load more", with models deleted or
	// moved here taken out until it's read again. Models come first in each page, then folders.
	let models = $derived(folder.models);
	let folders = $derived(folder.folders);
	// One table: the folders, then the models, as every list (Storage's too) has them.
	type Row =
		{ kind: 'model'; m: ModelEntry } | { kind: 'folder'; f: ModelFolder['folders'][number] };
	const rows: Row[] = $derived([
		...folders.map((f) => ({ kind: 'folder' as const, f })),
		...models.map((m) => ({ kind: 'model' as const, m }))
	]);
	let cursor = $derived(folder.cursor);
	let loading = $state(false);
	let failed = $state<string | null>(null);
	$effect.pre(() => {
		if (selection) selection.keys = models.map((m) => m.name);
	});

	/** The folder whose ⋯ menu was used, and what for. */
	let folderAction = $state<'rename' | 'move' | 'delete' | null>(null);
	/** The ⋯ menu a rename opened from. */
	let renameAnchor = $state<HTMLElement | null>(null);
	let folderOf = $state.raw<{ path: string; models: number }>({ path: '', models: 0 });
	function onFolder(f: { path: string; models: number }, action: 'rename' | 'move' | 'delete') {
		renameAnchor = openMenuTrigger();
		folderOf = f;
		folderAction = action;
	}

	/** How refs name a model of this scope (D162). */
	const refOf = (name: string) =>
		scope.project === null ? `${scope.org}/${name}` : `${scope.project}:${name}`;

	/** The model a dialog for one model acts on, as it was when opened. */
	let one = $state.raw<Pick<ModelEntry, 'name' | 'model' | 'versions'>>({
		name: '',
		model: '',
		versions: 0
	});
	$effect.pre(() => {
		const name = selection?.targets[0] ?? '';
		untrack(() => {
			one = models.find((m) => m.name === name) ?? { name, model: refOf(name), versions: 0 };
		});
	});

	function gone(names: string[]) {
		const out = new Set(names);
		models = models.filter((m) => !out.has(m.name));
		selection?.drop(names);
	}

	async function deleted(names: string[]) {
		gone(names);
		await invalidateAll();
	}

	/** Models renamed or moved: out of the list, read again if one landed in this folder. */
	async function landed(from: string[], to: string[], here = true) {
		gone(from);
		if (here && to.some((t) => parentOf(t) === path)) await invalidateAll();
	}

	/** A model renamed in this folder keeps its row, under the new name; elsewhere it leaves. */
	async function renamed(from: string, to: string) {
		if (parentOf(to) !== path) return landed([from], [to]);
		models = models.map((m) => (m.name === from ? { ...m, name: to, model: refOf(to) } : m));
		selection?.drop([from]);
		await invalidateAll();
	}

	const moved = (results: ModelMove[], to: Scope) => {
		const done = results.filter((r) => r.moved);
		return landed(
			done.map((r) => r.name),
			done.map((r) => r.to),
			to.project === scope.project
		);
	};

	async function more() {
		if (!cursor) return;
		loading = true;
		failed = null;
		try {
			const page = await modelCall<ModelFolder>(folderApi(scope, path, cursor));
			models = [...models, ...page.models];
			folders = [...folders, ...page.folders];
			cursor = page.cursor;
		} catch (e) {
			failed = (e as Error).message;
		} finally {
			loading = false;
		}
	}
</script>

{#if !rows.length && path}
	<EmptyState title={t('models.emptyFolder')} description={t('models.emptyFolderBody', { path })} />
{:else if !rows.length}
	<EmptyState
		title={scope.project === null
			? t('models.none')
			: t('models.noneInProject', { project: scope.project })}
		description={t('models.noneBody')}
	>
		<!-- Wider than the library's 28rem column, which cuts the longest lines. -->
		<CodeSample lang="python" code={modelSnippet(scope)} class="lg:-mx-16" />
		{#snippet actions()}
			<span class="w-full text-body text-balance text-muted-foreground">
				<Message text={t('models.pushFolder', { command: pushSnippet(scope) })}>
					{#snippet code(inner)}<code class="font-mono whitespace-nowrap">{inner}</code>{/snippet}
				</Message>
			</span>
		{/snippet}
	</EmptyState>
{:else}
	<DataTable
		columns={COLUMNS}
		{rows}
		key={(r) => (r.kind === 'model' ? r.m.name : `${r.f.path}/`)}
		label={t('common.models')}
		selection={selection ?? null}
		selectable={(r) => r.kind === 'model'}
		name={(r) => (r.kind === 'model' ? nameOf(r.m.name) : r.f.name)}
		menu={selection ? rowMenu : undefined}
		dense
		footer={cursor || failed ? footer : undefined}
	>
		{#snippet lead(r)}
			{#if r.kind === 'model'}<Icon name="box" />{:else}<Icon name="folder" />{/if}
		{/snippet}
		{#snippet cell(r, column)}
			{#if column === 'name'}
				<a
					class={['block truncate', ROW_LINK]}
					href={modelsHref(scope, r.kind === 'model' ? r.m.name : r.f.path)}
				>
					{r.kind === 'model' ? nameOf(r.m.name) : r.f.name}
				</a>
			{:else if r.kind === 'folder'}
				<!-- A folder has only its count of models, under Size: how much is in it. -->
				{#if column === 'size'}
					<span class="text-muted-foreground tabular-nums"
						>{t('models.count', { n: r.f.models })}</span
					>
				{/if}
			{:else if column === 'latest'}
				<span class="text-muted-foreground">
					{r.m.latest === null ? '' : `v${r.m.latest}`}
				</span>
			{:else if column === 'primary'}
				<span class="text-muted-foreground">
					{r.m.primary === null ? '' : `v${r.m.primary}`}
				</span>
			{:else if column === 'size'}
				<span class="text-muted-foreground">{r.m.size == null ? '' : bytes(r.m.size)}</span>
			{:else}
				<span class="text-muted-foreground" {@attach hint(dateTime(r.m.updated_at))}>
					{relativeTime(r.m.updated_at, now)}
				</span>
			{/if}
		{/snippet}
	</DataTable>
{/if}

{#snippet rowMenu(r: Row)}
	{#if selection && r.kind === 'model'}
		{@const on = selection.targetsFor(r.m.name)}
		<RowMenuItems
			many={on.length > 1 ? t('models.count', { n: on.length }) : null}
			onrename={() => {
				renameAnchor = openMenuTrigger();
				selection.act('rename', [r.m.name]);
			}}
			onmove={() => selection.act('move', on)}
			ondelete={() => selection.act('delete', on)}
		/>
	{:else if r.kind === 'folder'}
		<RowMenuItems
			onrename={() => onFolder(r.f, 'rename')}
			onmove={() => onFolder(r.f, 'move')}
			ondelete={() => onFolder(r.f, 'delete')}
		/>
	{/if}
{/snippet}

{#snippet footer()}
	{#if cursor}
		<Button variant="outline" onclick={more} pending={loading}>{t('common.loadMore')}</Button>
	{/if}
	{#if failed}
		<span class="text-body text-destructive" role="alert">{failed}</span>
	{/if}
{/snippet}

{#if selection}
	{@const many = selection.targets.length > 1}
	<FolderDialog
		bind:open={() => folderAction !== null, (o) => o || (folderAction = null)}
		action={folderAction ?? 'rename'}
		anchor={renameAnchor}
		{scope}
		path={folderOf.path}
		models={folderOf.models}
		{projects}
	/>
	<MoveModelsDialog
		bind:open={() => selection.action === 'move', (o) => o || selection.close('move')}
		{scope}
		from={path}
		names={selection.targets}
		{projects}
		onmoved={moved}
	/>
	<DeleteModelsDialog
		bind:open={() => many && selection.action === 'delete', (o) => o || selection.close('delete')}
		{scope}
		names={selection.targets}
		ondeleted={deleted}
	/>
	<DeleteModelDialog
		bind:open={() => !many && selection.action === 'delete', (o) => o || selection.close('delete')}
		{scope}
		info={one}
		ondeleted={() => deleted([one.name])}
	/>
	<RenameModelDialog
		bind:open={() => selection.action === 'rename', (o) => o || selection.close('rename')}
		anchor={renameAnchor}
		{scope}
		name={one.name}
		onrenamed={(to) => renamed(one.name, to)}
	/>
{/if}
