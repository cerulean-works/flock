<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { Scope } from '#lib/scope.ts';
	import { goto } from '$app/navigation';
	import {
		TRASH_DAYS,
		datasetCall,
		datasetsApi,
		datasetsHref,
		nameOf,
		parentOf
	} from '#lib/datasets.ts';

	interface Props {
		open: boolean;
		scope: Scope;
		path: string;
	}

	let { open = $bindable(), scope, path }: Props = $props();

	async function remove() {
		await datasetCall(datasetsApi(scope, 'delete'), { method: 'POST', body: { path } });
		toast.success(t('common.deleted', { name: nameOf(path) }));
		// S3 has no folders: one that only held this dataset is gone with it, so go up to the
		// nearest that's left (the root always is).
		let to = parentOf(path);
		while (to) {
			const res = await fetch(datasetsApi(scope, 'at', { path: to }));
			if (res.ok) break;
			to = parentOf(to);
		}
		await goto(datasetsHref(scope, to), { replace: true });
	}
</script>

<!-- Typing the path is the confirmation. -->
<ConfirmDialog
	bind:open
	title={t('datasets.deleteAsk', { n: 1, name: nameOf(path) })}
	description={t('datasets.restorable', { n: 1, days: TRASH_DAYS })}
	confirmLabel={t('datasets.deleteDataset')}
	confirmText={path}
	danger
	onconfirm={remove}
/>
