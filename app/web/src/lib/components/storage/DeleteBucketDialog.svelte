<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
	import { postAction } from '#lib/data/post-action.ts';
	import { t } from '#lib/i18n/index.ts';

	let { open = $bindable(), bucket }: { open: boolean; bucket: string } = $props();
</script>

<!-- Typing the name is the confirmation. -->
<ConfirmDialog
	bind:open
	title={t('models.deleteTitle', { name: bucket })}
	description={t('storage.deleteBucketBody')}
	confirmLabel={t('storage.deleteBucket')}
	confirmText={bucket}
	danger
	onconfirm={async () => {
		await postAction('?/deleteBucket', { bucket });
		toast.success(t('common.deleted', { name: bucket }));
	}}
/>
