<script lang="ts">
	import { ConfirmDialog, toast } from '@cerulean-works/ui';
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
		toast.success(`Removed ${tag}`);
		onremoved();
	}
</script>

<ConfirmDialog
	bind:open
	title="Remove the tag {tag}?"
	description="Code that loads {modelRef(
		scope,
		name
	)}@{tag} will stop working. Version {version} stays, and only the tag is removed."
	confirmLabel="Remove tag"
	danger
	onconfirm={remove}
/>
