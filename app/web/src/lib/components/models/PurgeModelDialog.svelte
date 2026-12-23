<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
	import { invalidateAll } from '$app/navigation';
	import { t } from '#lib/i18n/index.ts';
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
		toast.success(t('models.purged', { name: label }));
		await invalidateAll();
	}
</script>

<!-- Typing the name is the confirmation. -->
<ConfirmDialog
	bind:open
	title={t('models.purgeTitle', { name: label })}
	description={entry?.kind === 'model' ? t('models.purgeModelBody') : t('models.purgeVersionBody')}
	confirmLabel={t('models.deleteForGood')}
	confirmText={label}
	danger
	onconfirm={purge}
/>
