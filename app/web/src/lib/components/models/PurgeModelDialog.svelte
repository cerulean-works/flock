<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
	import { invalidateAll } from '$app/navigation';
	import { modelCall, modelsApi } from '#lib/models.ts';
	import type { ModelTrashEntry } from '#lib/types.ts';

	let {
		open = $bindable(),
		org,
		entry
	}: { open: boolean; org: string; entry: ModelTrashEntry | null } = $props();

	const label = $derived(
		!entry ? '' : entry.kind === 'model' ? entry.model : `${entry.model}@${entry.number}`
	);

	async function purge() {
		if (!entry) return;
		const kind = entry.kind === 'model' ? 'models' : 'versions';
		await modelCall(modelsApi(org, `-/trash/${kind}/${entry.id}`), { method: 'DELETE' });
		toast.success(`Deleted ${label} for good`);
		await invalidateAll();
	}
</script>

<!-- Typing the name is the confirmation. -->
<ConfirmDialog
	bind:open
	title="Delete {label} for good?"
	description={entry?.kind === 'model'
		? 'It’s removed from the trash with all its versions. There is no undo.'
		: 'It’s removed from the trash. Its number is never used again. There is no undo.'}
	confirmLabel="Delete for good"
	confirmText={label}
	danger
	onconfirm={purge}
/>
