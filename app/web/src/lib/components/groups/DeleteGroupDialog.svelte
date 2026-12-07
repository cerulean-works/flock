<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
	import { goto, invalidate } from '$app/navigation';
	import { page } from '$app/state';
	import { GROUPS, GroupsError, groupsApi, groupsCall, groupsHref } from '#lib/groups.ts';

	/**
	 * Deleting a group, confirmed: the group goes, its runs stay. From the group's own pages,
	 * off to the Groups page (the group's page, read again, would find it gone); from
	 * anywhere else (the sidebar), the page stays. Then the groups are read again.
	 */

	interface Props {
		open: boolean;
		entity: string;
		project: string;
		group: { id: number; name: string };
		/** Before leaving for the Groups page: e.g. closing the dialog the editor is in. */
		ondeleted?: () => void;
	}

	let { open = $bindable(false), entity, project, group, ondeleted }: Props = $props();

	async function remove() {
		try {
			await groupsCall(groupsApi(entity, project, String(group.id)), { method: 'DELETE' });
		} catch (err) {
			throw new Error(err instanceof GroupsError ? err.message : 'Couldn’t delete the group', {
				cause: err
			});
		}
		toast.success(`Deleted ${group.name}`);
		ondeleted?.();
		if (page.params.group === String(group.id))
			await goto(groupsHref(entity, project), { replaceState: true });
		await invalidate(GROUPS);
	}
</script>

<ConfirmDialog
	bind:open
	title="Delete {group.name}?"
	description="The group goes; its runs stay in the project, and in any other group they’re in."
	confirmLabel="Delete group"
	danger
	onconfirm={remove}
/>
