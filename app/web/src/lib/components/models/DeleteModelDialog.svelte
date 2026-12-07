<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
	import type { Scope } from '#lib/scope.ts';
	import { goto } from '$app/navigation';
	import { TRASH_DAYS, modelApi, modelCall, modelsHref } from '#lib/models.ts';
	import type { ModelInfo } from '#lib/types.ts';
	import { count } from '#lib/utils.ts';

	interface Props {
		open: boolean;
		scope: Scope;
		/** The model, as its page or the list has it. */
		info: Pick<ModelInfo, 'name' | 'model' | 'versions'>;
		/** Once deleted, in place of going to the list (the list's row menu). */
		ondeleted?: () => void | Promise<void>;
	}

	let { open = $bindable(), scope, info, ondeleted }: Props = $props();

	const versions = $derived(
		!info.versions
			? ''
			: `This deletes ${info.versions === 1 ? 'its only version' : `all ${count(info.versions, 'version')}`}. `
	);

	async function remove() {
		await modelCall(modelApi(scope, info.name), { method: 'DELETE' });
		toast.success(`Deleted ${info.model}`);
		if (ondeleted) await ondeleted();
		else await goto(modelsHref(scope), { replace: true });
	}
</script>

<!-- Typing the name is the confirmation. -->
<ConfirmDialog
	bind:open
	title="Delete {info.name}?"
	description="{versions}Org admins can restore it for {TRASH_DAYS} days."
	confirmLabel="Delete model"
	confirmText={info.model}
	danger
	onconfirm={remove}
/>
