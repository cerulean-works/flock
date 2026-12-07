<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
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
		toast.success(`Removed ${tag}`);
		onremoved();
	}
</script>

<ConfirmDialog
	bind:open
	title="Remove the tag {tag}?"
	description="Scripts and jobs that load this dataset by {tag} will stop working. Version {version} stays, and only the tag is removed."
	confirmLabel="Remove tag"
	danger
	onconfirm={remove}
/>
