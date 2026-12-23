<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { Scope } from '#lib/scope.ts';
	import { modelApi, modelCall, modelRef } from '#lib/models.ts';

	interface Props {
		open: boolean;
		scope: Scope;
		name: string;
		/** The version to make primary. */
		number: number;
		/** The primary version now. */
		current: number | null;
		onchanged: () => void;
	}

	let { open = $bindable(), scope, name, number, current, onchanged }: Props = $props();

	async function promote() {
		await modelCall(modelApi(scope, name, 'primary'), {
			method: 'PUT',
			body: { version: number }
		});
		toast.success(t('models.isPrimary', { version: number }));
		onchanged();
	}
</script>

<ConfirmDialog
	bind:open
	title={t('models.makePrimaryTitle', { version: number })}
	description={t('models.makePrimaryBody', {
		model: modelRef(scope, name),
		version: number,
		current: current === number ? null : current
	})}
	confirmLabel={t('models.makePrimary')}
	onconfirm={promote}
/>
