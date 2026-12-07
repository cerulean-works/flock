<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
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
		toast.success(`Version ${number} is primary`);
		onchanged();
	}
</script>

<ConfirmDialog
	bind:open
	title="Make version {number} primary?"
	description={current !== null && current !== number
		? `Loading ${modelRef(scope, name)} without a version will give version ${number} instead of ${current}.`
		: `Loading ${modelRef(scope, name)} without a version will give version ${number}.`}
	confirmLabel="Make primary"
	onconfirm={promote}
/>
