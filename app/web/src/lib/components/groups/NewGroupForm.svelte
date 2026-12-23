<script lang="ts">
	import { Input, toast } from '@cerulean-works/ui';
	import { goto, invalidate } from '$app/navigation';
	import AnchoredForm from '#lib/components/AnchoredForm.svelte';
	import {
		GROUPS,
		GroupsError,
		groupHref,
		groupsApi,
		groupsCall,
		toFlockFilter,
		type Group
	} from '#lib/groups.ts';
	import { t } from '#lib/i18n/index.ts';
	import { newGroup } from '#lib/workspace/new-group.svelte.ts';
	import type { Workspace } from '#lib/workspace/workspace.svelte.ts';

	/**
	 * **New group…** from a runs menu: the runs it was opened on, named here, made a group by hand
	 * (D216) as the editor's Manual mode makes one. The page stays; a toast opens the group.
	 */
	let { ws }: { ws: Workspace } = $props();

	let name = $state('');
	let pending = $state(false);
	let error = $state<string | null>(null);

	// Each opening starts from the name offered for its runs.
	$effect(() => {
		if (newGroup.open) {
			name = newGroup.name;
			error = null;
		}
	});

	async function create() {
		const trimmed = name.trim();
		if (!trimmed) {
			error = t('groups.nameTheGroup');
			return;
		}
		const { entity, project } = ws.meta;
		const ids = [...newGroup.ids];
		pending = true;
		error = null;
		try {
			const created = await groupsCall<Group>(groupsApi(entity, project), {
				method: 'POST',
				// No rule, exactly these runs, as a group made by hand in the editor.
				body: { name: trimmed, filter: toFlockFilter([]), runs: ids }
			});
			await invalidate(GROUPS);
			for (const id of ids) ws.selected.delete(id);
			newGroup.open = false;
			const href = groupHref(entity, project, created.id);
			toast.success(t('groups.createdWithRuns', { name: created.name, n: ids.length }), {
				action: { label: t('common.open'), onClick: () => void goto(href) }
			});
		} catch (e) {
			error = e instanceof GroupsError ? e.message : t('groups.couldntCreate');
		} finally {
			pending = false;
		}
	}
</script>

<AnchoredForm
	bind:open={newGroup.open}
	anchor={newGroup.anchor}
	title={t('groups.newGroup')}
	submit={t('groups.createRuns', { n: newGroup.ids.length })}
	{pending}
	{error}
	align="start"
	onsubmit={create}
>
	<Input
		bind:value={name}
		oninput={() => (error = null)}
		aria-label={t('groups.groupName')}
		placeholder={t('groups.groupName')}
		autocomplete="off"
		spellcheck="false"
		aria-invalid={!!error}
	/>
</AnchoredForm>
