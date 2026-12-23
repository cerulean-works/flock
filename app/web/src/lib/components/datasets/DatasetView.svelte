<script lang="ts">
	import { Button, ConfirmDialog, DropdownMenu, Icon, hint, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import OriginMark from './OriginMark.svelte';
	import type { Scope } from '#lib/scope.ts';
	import { SvelteSet } from 'svelte/reactivity';
	import { enhance } from '$app/forms';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import DetailPage from '#lib/components/DetailPage.svelte';
	import VersionPicker from '#lib/components/VersionPicker.svelte';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { postAction } from '#lib/data/post-action.ts';
	import {
		DATASETS_BUCKET,
		datasetCall,
		datasetsApi,
		datasetsHref,
		nameOf,
		parentOf,
		refScope
	} from '#lib/datasets.ts';
	import { objectHref } from '#lib/storage.ts';
	import type { Crumb } from '#lib/storage.ts';
	import type { Access, DatasetInfo, S3Config, VersionsPage } from '#lib/types.ts';
	import { withParam } from '#lib/workspace/url.ts';
	import type { BlendStart } from '#lib/forks.ts';
	import AboutTab from './AboutTab.svelte';
	import BlendDialog from './BlendDialog.svelte';
	import ForkDialog from './ForkDialog.svelte';
	import IndependentDialog from './IndependentDialog.svelte';
	import ColumnsPicker from './ColumnsPicker.svelte';
	import DatasetProperties from './DatasetProperties.svelte';
	import DeleteDatasetDialog from './DeleteDatasetDialog.svelte';
	import RenameDialog from './RenameDialog.svelte';
	import { openMenuTrigger } from '../AnchoredForm.svelte';
	import RowsTab from './RowsTab.svelte';
	import S3AccessDialog from './S3AccessDialog.svelte';
	import SchemaTab from './SchemaTab.svelte';
	import TraceProperties from './TraceProperties.svelte';
	import TraceTab from './TraceTab.svelte';
	import VersionsTab from './VersionsTab.svelte';
	import BarSearch from '#lib/components/BarSearch.svelte';
	import { type Trace, holdsTraces } from '#lib/traces.ts';

	interface Props {
		scope: Scope;
		path: string;
		/** The header's steps before the name, such as Datasets › pretrain. */
		trail?: Crumb[];
		/** The dataset at the version shown; null when Lance couldn't read it (`failed` says why). */
		info: DatasetInfo | null;
		failed: string | null;
		/** The `?version=` asked for (a number or a tag), null for the latest. */
		requested: string | null;
		/** The S3 proxy, for the Access in S3 dialog. */
		s3: S3Config;
		/** Where it is in flock-datasets (under `-projects/` for a project's, D160). */
		objectKey?: string;
		/**
		 * What the viewer may do: admins also make it public or private; from outside the org
		 * (`public`) it's read-only, with nothing of S3 (D115).
		 */
		access?: Access;
		now: number;
		/** The org's projects, for the fork dialog's scope picker (023 across 022's scopes). */
		projects?: readonly string[];
	}

	let {
		scope,
		path,
		trail = [],
		info,
		failed,
		requested,
		s3,
		objectKey = path,
		access = 'member',
		now,
		projects = []
	}: Props = $props();

	const isPublic = $derived(!!info?.public);

	type Tab = 'about' | 'rows' | 'trace' | 'schema' | 'versions';
	const traced = $derived(!!info && holdsTraces(info));
	const TABS = $derived<{ value: Tab; label: string }[]>([
		{ value: 'about', label: t('datasets.about') },
		{ value: 'rows', label: t('datasets.viewer') },
		...(traced ? [{ value: 'trace' as const, label: t('datasets.trace') }] : []),
		{ value: 'schema', label: t('datasets.schema') },
		{ value: 'versions', label: t('common.versions') }
	]);
	// In the URL, so a tab can be linked to; switching never re-runs the page's load.
	let tabOverride = $state<Tab | null>(null);
	const urlTab = $derived<Tab>(
		TABS.find((t) => t.value === page.url.searchParams.get('tab'))?.value ?? 'about'
	);
	const tab = $derived(tabOverride ?? urlTab);

	/** Columns the viewer hid, kept across versions; ones a version lacks are ignored. */
	const hidden = new SvelteSet<string>();

	function setTab(t: Tab) {
		if (t === tab) return;
		tabOverride = t;
		let to = withParam(page.url, 'tab', t === 'about' ? null : t);
		to = withParam(new URL(to, page.url.origin), 'offset', null);
		void goto(to, { replace: true, reset: false }).finally(() => (tabOverride = null));
	}

	// The trace shown, in the URL as it was typed: its id, or its run and seed.
	const traceNamed = $derived(page.url.searchParams.get('trace'));
	let trace = $state<Trace | null>(null);
	let search = $derived(traceNamed ?? '');
	const traceHref = (named: string | null) =>
		withParam(new URL(withParam(page.url, 'tab', 'trace'), page.url.origin), 'trace', named);

	/** Counts the times the trace shown was asked for again, to read it again. */
	let asked = $state(0);
	function openTrace(e: KeyboardEvent) {
		if (e.key !== 'Enter') return;
		const named = search.trim() || null;
		if (named === traceNamed) asked += 1;
		else void goto(traceHref(named), { reset: false });
	}

	/** Where to see another version: `?version=`, the tab kept. */
	const versionHref = (version: string | null) => withParam(page.url, 'version', version);

	/** The newest versions for the picker, each with its tags and whether it's the latest. */
	const readVersions = (signal: AbortSignal) =>
		datasetCall<VersionsPage>(datasetsApi(scope, 'versions', { path }), { signal }).then((p) =>
			p.versions.map((v) => ({
				number: v.version,
				names: v.version === p.latest ? ['latest', ...v.tags] : v.tags
			}))
		);

	const newer = $derived(
		info && info.latest_version !== null && info.latest_version > info.version
			? info.latest_version
			: null
	);
	// Tags, read again after one changes in the Versions tab. The version shown stays as it is,
	// even if a tag it was opened by moved (D96).
	let freshTags = $state<DatasetInfo['tags'] | null>(null);
	const allTags = $derived(freshTags ?? info?.tags ?? []);
	const tags = $derived(allTags.filter((t) => t.version === info?.version));

	async function refreshTags() {
		if (!info) return;
		try {
			const got = await datasetCall<DatasetInfo>(
				datasetsApi(scope, 'info', { path, version: info.version })
			);
			freshTags = got.tags;
		} catch {
			// The header keeps the tags it had; the Versions tab shows the change.
		}
	}

	let forking = $state(false);
	let blending = $state(false);
	let independent = $state(false);
	/** Datasets reading this one keep it in place (D177): Rename and Delete say so. */
	const held = $derived(
		info?.dependents?.count ? t('datasets.held', { n: info.dependents.count }) : null
	);
	/** "Blend again…" (D179): the same blend, with the next seed. */
	const blendStart = $derived.by((): BlendStart | null => {
		const o = info?.origin;
		if (!o || o.kind !== 'blend') return null;
		const fraction = o.spec.mode === 'fraction';
		return {
			sources: o.sources.map((s) => ({
				path: s.path,
				version: String(s.version),
				amount: fraction ? String(Math.round((s.fraction ?? 0) * 10000) / 100) : String(s.rows)
			})),
			mode: fraction ? 'fraction' : 'rows',
			total: o.spec.mode === 'fraction' ? String(o.spec.total) : undefined,
			seed: o.seed + 1,
			replace: o.replace,
			columns: o.columns,
			to: `${path}-${o.seed + 1}`
		};
	});
	let accessing = $state(false);
	let renaming = $state(false);
	let renameAnchor = $state<HTMLElement | null>(null);
	let deleting = $state(false);
	let publishing = $state(false);

	// Making it private again needs no confirmation.
	const unpublishing = new Mutation({
		toastErrors: true,
		success: () => t('datasets.nowPrivate', { name: nameOf(path) })
	});
	let unpublish = $state<HTMLFormElement>();
</script>

{#snippet badges()}
	{#if info}
		<VersionPicker
			version={info.version}
			{requested}
			tags={allTags}
			read={readVersions}
			{versionHref}
		/>
	{/if}
	{#if info?.origin?.kind === 'blend'}
		<!-- The list's mark for a dataset's kind, wherever it shows. -->
		<OriginMark origin="blend" />
	{/if}
	{#if isPublic}
		<span
			class="flex translate-y-px items-center gap-1 text-small text-muted-foreground"
			{@attach hint(t('datasets.publicHint'))}
		>
			<Icon name="globe" size="xs" />
			{t('datasets.public')}
		</span>
	{/if}
	{#if newer !== null}
		<a
			class="translate-y-px text-small text-link underline-offset-3 hover:underline max-sm:hidden"
			href={versionHref(String(newer))}
			{@attach hint(t('datasets.newerHint'))}>{t('datasets.newerAvailable', { version: newer })}</a
		>
	{/if}
{/snippet}

{#snippet traceSearch(slash: boolean)}
	<BarSearch
		bind:value={search}
		things={t('datasets.tracesNoun')}
		placeholder={t('datasets.tracePlaceholder')}
		open
		{slash}
		onkeydown={openTrace}
	/>
{/snippet}

{#snippet controls()}
	{#if tab === 'trace'}
		<div class="w-80 max-sm:hidden">{@render traceSearch(true)}</div>
	{/if}
	{#if tab === 'rows' && info}
		<ColumnsPicker names={info.schema.map((f) => f.name)} {hidden} />
	{/if}
	{#if access !== 'public'}
		{#if info}
			<Button variant="quiet" size="bar" onclick={() => (forking = true)} icon="git-fork">
				<span class="max-sm:sr-only">{t('datasets.fork')}</span>
			</Button>
		{/if}
		<!-- Renaming, the files, visibility and deletion: less often, so tucked away, as a run's
		     and a project's are. -->
		<DropdownMenu.Root>
			<DropdownMenu.Trigger
				variant="quiet"
				size="icon-bar"
				aria-label={t('datasets.moreActions')}
				disabled={unpublishing.pending}
				icon="ellipsis"
			/>
			<DropdownMenu.Content align="end" class="w-48">
				<DropdownMenu.Item
					disabled={!!held}
					{@attach hint(held ?? undefined)}
					onSelect={() => {
						renameAnchor = openMenuTrigger();
						renaming = true;
					}}
					icon="pencil"
				>
					{t('common.renameMore')}
				</DropdownMenu.Item>
				<DropdownMenu.Item onSelect={() => (accessing = true)} icon="plug">
					{t('datasets.accessInS3')}
				</DropdownMenu.Item>
				<DropdownMenu.Item
					href={objectHref(scope.org, DATASETS_BUCKET, `${objectKey}/`)}
					icon="folder-open">{t('datasets.browseFiles')}</DropdownMenu.Item
				>
				{#if access === 'admin' && info && scope.project === null}
					<DropdownMenu.Separator />
					{#if isPublic}
						<DropdownMenu.Item onSelect={() => unpublish?.requestSubmit()} icon="lock">
							{t('datasets.makePrivate')}
						</DropdownMenu.Item>
					{:else}
						<DropdownMenu.Item onSelect={() => (publishing = true)} icon="globe">
							{t('datasets.makePublicMore')}
						</DropdownMenu.Item>
					{/if}
				{/if}
				<DropdownMenu.Separator />
				<DropdownMenu.Item
					variant="destructive"
					disabled={!!held}
					{@attach hint(held ?? undefined)}
					onSelect={() => (deleting = true)}
					icon="trash"
				>
					{t('common.deleteMore')}
				</DropdownMenu.Item>
			</DropdownMenu.Content>
		</DropdownMenu.Root>
	{/if}
{/snippet}

{#snippet properties()}
	{#if tab === 'trace'}
		{#if trace}<TraceProperties {trace} />{/if}
	{:else if info}
		<DatasetProperties
			{scope}
			{info}
			tags={tags.map((t) => t.name)}
			onblendagain={access !== 'public' && blendStart ? () => (blending = true) : undefined}
			onindependent={access !== 'public' && info.origin && !info.origin.independent
				? () => (independent = true)
				: undefined}
		/>
	{/if}
{/snippet}

<DetailPage
	title={nameOf(path)}
	{trail}
	{badges}
	tabs={TABS}
	{tab}
	ontab={setTab}
	tabsLabel={t('datasets.dataset')}
	{controls}
	properties={(tab === 'about' && info) || (tab === 'trace' && trace?.calls.length)
		? properties
		: undefined}
	flush={tab !== 'about' && !!info && !failed}
>
	{#if tab === 'about'}
		<AboutTab {scope} {path} />
	{:else if failed || !info}
		<p class="text-body text-destructive" role="alert">
			{failed ?? t('datasets.unreadable')}
		</p>
	{:else if tab === 'rows'}
		{#key info.version}
			<RowsTab {scope} {path} {info} {hidden} traceHref={traced ? traceHref : undefined} />
		{/key}
	{:else if tab === 'trace'}
		<!-- A phone's view bar has room for the tabs alone. -->
		<div class="px-5 pt-3 sm:hidden">{@render traceSearch(false)}</div>
		{#key `${info.version} ${asked} ${traceNamed}`}
			<TraceTab {scope} {path} version={info.version} search={traceNamed} bind:trace />
		{/key}
	{:else if tab === 'schema'}
		<SchemaTab {info} />
	{:else}
		<VersionsTab
			{scope}
			{path}
			shown={info.version}
			{versionHref}
			ontags={refreshTags}
			readonly={access === 'public'}
			{now}
		/>
	{/if}
</DetailPage>

{#if access !== 'public'}
	<S3AccessDialog bind:open={accessing} {scope} {path} {objectKey} {s3} />
	<RenameDialog bind:open={renaming} anchor={renameAnchor} {scope} {path} />
	<DeleteDatasetDialog bind:open={deleting} {scope} {path} />
	{#if info}
		<ForkDialog bind:open={forking} {scope} {path} version={info.version} {projects} />
		<IndependentDialog bind:open={independent} {scope} {path} size={info.data_size} />
	{/if}
	{#if blendStart}
		<BlendDialog
			bind:open={blending}
			{scope}
			folder={parentOf(path)}
			start={blendStart}
			onstarted={(job) => {
				const where = refScope(scope.org, job.dest);
				void goto(datasetsHref(where.scope, parentOf(where.path)));
			}}
		/>
	{/if}
{/if}
{#if access === 'admin' && scope.project === null}
	<ConfirmDialog
		bind:open={publishing}
		title={t('datasets.makePublicAsk', { name: nameOf(path) })}
		description={t('datasets.makePublicHint')}
		confirmLabel={t('datasets.makePublic')}
		danger
		onconfirm={async () => {
			await postAction('?/visibility', { public: 'true' });
			toast.success(t('datasets.nowPublic', { name: nameOf(path) }));
		}}
	/>
	<form
		method="POST"
		action="?/visibility"
		bind:this={unpublish}
		use:enhance={unpublishing.enhance}
		hidden
	>
		<input type="hidden" name="public" value="false" />
	</form>
{/if}
