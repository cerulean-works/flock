<script lang="ts">
	import { Chip, EmptyState, Icon, StateMark, hint, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { accountHref } from '#lib/settings.ts';
	import { onDestroy, onMount, untrack } from 'svelte';
	import { isHttpError } from '@sveltejs/kit';
	import { goto, refreshAll } from '$app/navigation';
	import { page } from '$app/state';
	import CodeSample from '#lib/components/CodeSample.svelte';
	import Message from '#lib/components/Message.svelte';
	import RunView from '#lib/components/RunView.svelte';
	import { clearRunPages, forgetProject, loadRunPage } from '#lib/data/cache.ts';
	import type { ProjectEvent } from '#lib/data/live.ts';
	import { wandbSnippet } from '#lib/snippets.ts';
	import { lastView } from '#lib/workspace/project-view.svelte.ts';
	import { leftWorkspace, rememberFilters, showingProject } from '#lib/workspace/remembered.ts';
	import { entityHref, workspaceHrefWith } from '#lib/workspace/url.ts';
	import { Workspace, setWorkspace } from '#lib/workspace/workspace.svelte.ts';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	// The charts catalog includes the same projected table cells. Once ready, one live
	// workspace serves Table, Visualize and Charts, including changes received on Table.
	let prepared = $state.raw<{
		source: typeof data.runs;
		result: Awaited<ReturnType<typeof loadRunPage>>;
		ui: NonNullable<typeof data.chartUI>;
	}>();
	const current = $derived(prepared?.source === data.runs ? prepared : undefined);
	const ws = new Workspace(
		() => current?.result.meta ?? data.meta,
		() => current?.result.page ?? data.runs,
		() => data.people
	);
	setWorkspace(ws);

	let loading: { source: typeof data.runs; promise: ReturnType<typeof loadRunPage> } | undefined;
	function prepareCatalog() {
		const { runs: source, meta, viewer } = data;
		if (loading?.source === source) return loading.promise;
		const promise = loadRunPage(
			fetch,
			meta.entity,
			meta.project,
			source.query,
			null,
			'charts',
			viewer,
			true
		);
		loading = { source, promise };
		void promise.catch(() => {
			if (loading?.promise === promise) loading = undefined;
		});
		return promise;
	}

	$effect(() => {
		const source = data.runs;
		if (source.layout !== 'table' || !source.runs.length) return;
		let cancelled = false;
		let frame = requestAnimationFrame(() => {
			frame = requestAnimationFrame(() => {
				if (cancelled) return;
				void Promise.all([prepareCatalog(), import('#lib/components/chart-view.ts')])
					.then(([result, ui]) => {
						if (!cancelled) prepared = { source, result, ui };
					})
					.catch((err) => {
						if (
							!cancelled &&
							(isHttpError(err, 401) || isHttpError(err, 403) || isHttpError(err, 404))
						) {
							void refreshAll();
						}
					});
			});
		});
		return () => {
			cancelled = true;
			cancelAnimationFrame(frame);
		};
	});

	// Lets performance tooling measure navigation-start → interactive.
	onMount(() => performance.mark('workspace:hydrated'));

	// Opened from the server (no load ran here to bring back the filters it was left with): the
	// same once hydrated.
	onMount(() => {
		const { entity, project } = page.params as { entity: string; project: string };
		if (showingProject(entity, project)) return;
		const filters = rememberFilters(entity, project, page.url.searchParams);
		if (filters)
			void goto(workspaceHrefWith(entity, project, page.url.search, { filters, page: null }), {
				replaceState: true
			});
	});
	onDestroy(leftWorkspace);

	// The viewer's panel arrangement for this project, once hydrated (the server can't know it).
	$effect(() => {
		void [ws.meta.entity, ws.meta.project];
		untrack(() => ws.restoreLayout());
	});

	// Someone else renamed or deleted the project: follow it, or leave.
	// The same toast id as the dialogs' own, so a change made here isn't announced twice.
	function onproject(e: ProjectEvent) {
		const { entity, project } = ws.meta;
		if (e.visibility === 'private') {
			// Made private while an outsider watched: reading it again sends them to sign in, or
			// to the 404 page.
			toast(t('runs.noLongerPublic', { project }), { id: 'project' });
			forgetProject(entity, project);
			void refreshAll();
			return;
		}
		if (e.deleted) {
			forgetProject(entity, project);
			toast(t('runs.projectDeleted', { project }), { id: 'project' });
			void goto(entityHref(entity), { replaceState: true });
			return;
		}
		const to = e.renamed_to ?? project;
		toast(t('runs.projectRenamed', { to }), { id: 'project' });
		clearRunPages();
		void goto(workspaceHrefWith(entity, to, page.url.search, {}), {
			replaceState: true
		});
	}

	/** Outside the org: read-only, with no run actions (D116). */
	const readonly = $derived(data.shell.access === 'public');
	const visibility = $derived(data.project?.visibility ?? 'private');
	const description = $derived(data.project?.description ?? null);
</script>

{#snippet marks()}
	{#if description}
		<!-- What the project is for, on an info mark's hover. -->
		<span class="inline-flex text-muted-foreground" role="img" {@attach hint(description)}>
			<Icon name="info" size="sm" />
		</span>
	{/if}
	{#if visibility === 'public'}
		<!-- Beside a public project's name, for members and outsiders alike (D116). -->
		<span class="inline-flex" {@attach hint(t('runs.publicHint'))}>
			<Chip label={t('runs.public')} />
		</span>
	{/if}
{/snippet}

<svelte:head>
	<title>{ws.meta.project} · {data.shell.orgName ?? ws.meta.entity}</title>
</svelte:head>

<RunView
	chartUI={current?.ui ?? data.chartUI}
	{prepareCatalog}
	title={t('common.runs')}
	badges={description || visibility === 'public' ? marks : undefined}
	initialView={lastView(data.shell.projectView)}
	remember
	evalPreset
	{onproject}
	{readonly}
	nameW={data.shell.nameW}
	tableW={data.shell.tableW}
	stacked={data.shell.stacked}
	tableH={data.shell.tableH}
>
	{#snippet actions()}
		<!-- The live stream says nothing while it's connected: only a lost connection is news. -->
		{#if ws.connection === 'offline'}
			<span class="connection flex" role="status">
				<StateMark
					state="preempting"
					label={t('runs.reconnecting')}
					class="text-muted-foreground"
				/>
			</span>
		{/if}
	{/snippet}
	{#snippet empty()}
		{#if readonly}
			<EmptyState
				class="empty absolute inset-0 z-4 overflow-y-auto bg-background"
				title={t('runs.none')}
				description={t('runs.noneReadonly')}
			/>
		{:else}
			<EmptyState
				class="empty absolute inset-0 z-4 overflow-y-auto bg-background"
				title={t('runs.none')}
				description={t('runs.noneDescription')}
			>
				<!-- Wider than the library's 28rem column, which cuts the snippet's longest line. -->
				<CodeSample
					lang="python"
					code={wandbSnippet(ws.meta.entity, ws.meta.project)}
					class="lg:-mx-16"
				/>
				{#snippet actions()}
					<span class="text-body text-balance text-muted-foreground">
						<Message text={t('runs.signInWithKey')}>
							{#snippet link(inner)}
								<a class="text-link underline-offset-3 hover:underline" href={accountHref('keys')}
									>{inner}</a
								>
							{/snippet}
						</Message>
					</span>
				{/snippet}
			</EmptyState>
		{/if}
	{/snippet}
</RunView>
