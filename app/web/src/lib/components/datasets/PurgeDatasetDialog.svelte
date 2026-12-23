<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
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
		toast.success(t('datasets.purged', { path: entry.path }));
		await invalidateAll();
	}
</script>

<!-- Typing the path is the confirmation. -->
<ConfirmDialog
	bind:open
	title={t('datasets.purgeAsk', { path: entry?.path ?? '' })}
	description={t('datasets.purgeHint', { folder: entry?.kind === 'folder' })}
	confirmLabel={t('datasets.purge')}
	confirmText={entry?.path ?? ''}
	danger
	onconfirm={purge}
/>
