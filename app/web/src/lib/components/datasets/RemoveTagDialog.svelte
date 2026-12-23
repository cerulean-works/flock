<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { Scope } from '#lib/scope.ts';
	import { datasetCall, datasetsApi } from '#lib/datasets.ts';

	interface Props {
		open: boolean;
		scope: Scope;
		path: string;
		tag: string;
		/** The version it's on. */
		version: number;
		onremoved: () => void;
	}

	let { open = $bindable(), scope, path, tag, version, onremoved }: Props = $props();

	async function remove() {
		await datasetCall(datasetsApi(scope, `tags/${encodeURIComponent(tag)}`, { path }), {
			method: 'DELETE'
		});
		toast.success(t('datasets.tagRemoved', { tag }));
		onremoved();
	}
</script>

<ConfirmDialog
	bind:open
	title={t('datasets.removeTagAsk', { tag })}
	description={t('datasets.removeTagHint', { tag, version })}
	confirmLabel={t('datasets.removeTag')}
	danger
	onconfirm={remove}
/>
