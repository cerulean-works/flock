<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { Scope } from '#lib/scope.ts';
	import { goto } from '$app/navigation';
	import { TRASH_DAYS, modelApi, modelCall, modelsHref } from '#lib/models.ts';
	import type { ModelInfo } from '#lib/types.ts';

	interface Props {
		open: boolean;
		scope: Scope;
		/** The model, as its page or the list has it. */
		info: Pick<ModelInfo, 'name' | 'model' | 'versions'>;
		/** Once deleted, in place of going to the list (the list's row menu). */
		ondeleted?: () => void | Promise<void>;
	}

	let { open = $bindable(), scope, info, ondeleted }: Props = $props();

	async function remove() {
		await modelCall(modelApi(scope, info.name), { method: 'DELETE' });
		toast.success(t('common.deleted', { name: info.model }));
		if (ondeleted) await ondeleted();
		else await goto(modelsHref(scope), { replace: true });
	}
</script>

<!-- Typing the name is the confirmation. -->
<ConfirmDialog
	bind:open
	title={t('models.deleteTitle', { name: info.name })}
	description={t('models.deleteBody', { versions: info.versions, days: TRASH_DAYS })}
	confirmLabel={t('models.deleteModel')}
	confirmText={info.model}
	danger
	onconfirm={remove}
/>
