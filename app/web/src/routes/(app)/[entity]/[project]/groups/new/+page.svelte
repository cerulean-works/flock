<script lang="ts">
	import { PageHeader, Tabs, hint } from '@cerulean-works/ui';
	import { untrack } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { trailTo } from '#lib/trail.ts';
	import AutoGroups from '#lib/components/groups/AutoGroups.svelte';
	import GroupEditor from '#lib/components/groups/GroupEditor.svelte';
	import { fromFlockFilter, groupsHref, newGroupHref, rowsOf, type Proposal } from '#lib/groups.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const entity = $derived(page.params.entity!);
	const project = $derived(page.params.project!);

	/**
	 * Two ways to make groups: **Auto**, where the assistant proposes them in a conversation
	 * (the default when it's on), and **Manual**, the editor (D223). A URL that brings a draft
	 * along (a suggestion, an ungrouped run) opens Manual; `?tab=` picks one.
	 */
	type Tab = 'auto' | 'manual';
	const available = $derived(!!data.groupList?.assistant);
	const prefilled = $derived(
		data.prefill.runs.length > 0 || data.prefill.filters.length > 0 || !!data.prefill.name
	);
	const asked = $derived(page.url.searchParams.get('tab'));
	const initial = (): Tab =>
		asked === 'auto' || asked === 'manual' ? asked : prefilled || !available ? 'manual' : 'auto';

	let tab = $state<Tab>(untrack(initial));
	/** Auto stays mounted once opened, so its conversation survives a trip to Manual. */
	let autoOpened = $state(untrack(() => tab === 'auto'));
	/** Manual too, so its draft survives a trip to Auto. */
	let manualOpened = $state(untrack(() => tab === 'manual'));

	// A new draft in the URL (a sidebar suggestion, **Edit manually**) shows Manual.
	$effect.pre(() => {
		void page.url.search;
		if (untrack(() => prefilled)) untrack(() => show('manual'));
	});

	function show(next: Tab) {
		tab = next;
		if (next === 'auto') autoOpened = true;
		else manualOpened = true;
	}

	/** Manual, seeded with a proposal's runs, filter and name when one is given. */
	function manual(p?: Proposal, name?: string) {
		if (!p) return show('manual');
		void goto(
			newGroupHref(entity, project, {
				runs: p.runs,
				filters: fromFlockFilter(p.filter ?? {}) ?? [],
				name: name?.trim() || p.name
			})
		).then(() => show('manual'));
	}

	const rows = $derived(rowsOf(data.runs));
</script>

<svelte:head>
	<title>{t('groups.newGroup')} · {project} · {data.shell.orgName ?? entity}</title>
</svelte:head>

<!-- The two ways in: underline tabs at the view bar's start, Auto's or the editor's. -->
{#snippet tabs()}
	<Tabs.Root value={tab} onValueChange={(v) => show(v as Tab)}>
		<Tabs.List aria-label={t('groups.howToMake')}>
			<Tabs.Trigger value="auto" icon="sparkles" {@attach hint(t('groups.autoHint'))}>
				{t('groups.auto')}
			</Tabs.Trigger>
			<Tabs.Trigger value="manual" icon="sliders-horizontal" {@attach hint(t('groups.manualHint'))}>
				{t('groups.manual')}
			</Tabs.Trigger>
		</Tabs.List>
	</Tabs.Root>
{/snippet}

<div class="flex min-h-0 flex-1 flex-col">
	{#if autoOpened}
		<div class={['min-h-0 flex-1 flex-col', tab === 'auto' ? 'flex' : 'hidden']}>
			<PageHeader
				title={t('groups.newGroup')}
				breadcrumbs={trailTo(t('groups.newGroup'), {
					steps: [{ label: t('common.groups'), href: groupsHref(entity, project) }]
				})}
				toolbar={tabs}
			/>
			<AutoGroups
				{entity}
				{project}
				{rows}
				groupList={data.groupList}
				{available}
				onmanual={manual}
			/>
		</div>
	{/if}

	{#if manualOpened}
		<!-- Keyed by the URL's prefill, so a suggestion opened from here starts a fresh draft. -->
		<div class={['min-h-0 flex-1 flex-col', tab === 'manual' ? 'flex' : 'hidden']}>
			{#key page.url.search}
				<GroupEditor
					{entity}
					{project}
					runs={data.runs}
					summaryKeys={data.summaryKeys}
					people={data.people}
					groupList={data.groupList}
					prefill={data.prefill}
					tabs={available ? tabs : undefined}
				/>
			{/key}
		</div>
	{/if}
</div>
