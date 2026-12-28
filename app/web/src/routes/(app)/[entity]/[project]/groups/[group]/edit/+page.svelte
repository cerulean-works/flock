<script lang="ts">
	import { page } from '$app/state';
	import GroupEditor from '#lib/components/groups/GroupEditor.svelte';
	import { t } from '#lib/i18n/index.ts';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const entity = $derived(page.params.entity!);
	const project = $derived(page.params.project!);
</script>

<svelte:head>
	<title
		>{t('groups.editTitle', { name: data.group.name })} · {project} · {data.shell.orgName ??
			entity}</title
	>
</svelte:head>

{#key data.group.id}
	<GroupEditor
		{entity}
		{project}
		runs={data.runs}
		summaryKeys={data.summaryKeys}
		people={data.people}
		groupList={data.groupList}
		group={data.group}
		fresh={data.fresh}
	/>
{/key}
