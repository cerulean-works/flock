<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { Scope } from '#lib/scope.ts';
	import { modelApi, modelCall, modelRef } from '#lib/models.ts';

	interface Props {
		open: boolean;
		scope: Scope;
		name: string;
		tag: string;
		/** The version it's on. */
		version: number;
		onremoved: () => void;
	}

	let { open = $bindable(), scope, name, tag, version, onremoved }: Props = $props();

	async function remove() {
		await modelCall(modelApi(scope, name, `tags/${encodeURIComponent(tag)}`), {
			method: 'DELETE'
		});
		toast.success(t('models.tagRemoved', { tag }));
		onremoved();
	}
</script>

<ConfirmDialog
	bind:open
	title={t('models.removeTagTitle', { tag })}
	description={t('models.removeTagBody', { ref: `${modelRef(scope, name)}@${tag}`, version })}
	confirmLabel={t('models.removeTag')}
	danger
	onconfirm={remove}
/>
