<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
	import { postAction } from '#lib/data/post-action.ts';

	let { open = $bindable(), bucket }: { open: boolean; bucket: string } = $props();
</script>

<!-- Typing the name is the confirmation. -->
<ConfirmDialog
	bind:open
	title="Delete {bucket}?"
	description="Deletes the bucket and every object in it, for everyone in the organization. There is no undo. The name can be used again once the S3 server has emptied it."
	confirmLabel="Delete bucket"
	confirmText={bucket}
	danger
	onconfirm={async () => {
		await postAction('?/deleteBucket', { bucket });
		toast.success(`Deleted ${bucket}`);
	}}
/>
