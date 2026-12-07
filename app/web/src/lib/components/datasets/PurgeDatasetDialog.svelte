<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
	import { invalidateAll } from '$app/navigation';
	import { datasetCall, datasetsApi } from '#lib/datasets.ts';
	import type { TrashEntry } from '#lib/types.ts';

	let {
		open = $bindable(),
		org,
		entry
	}: { open: boolean; org: string; entry: TrashEntry | null } = $props();

	async function purge() {
		if (!entry) return;
		await datasetCall(datasetsApi({ org, project: entry.project ?? null }, `trash/${entry.id}`), {
			method: 'DELETE'
		});
		toast.success(`Deleted ${entry.path} for good`);
		await invalidateAll();
	}
</script>

<!-- Typing the path is the confirmation. -->
<ConfirmDialog
	bind:open
	title="Delete {entry?.path} for good?"
	description="It’s removed from the trash with {entry?.kind === 'folder'
		? 'everything in it'
		: 'all its versions'}. There is no undo."
	confirmLabel="Delete for good"
	confirmText={entry?.path ?? ''}
	danger
	onconfirm={purge}
/>
