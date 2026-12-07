<script lang="ts">
	import { AlertDialog, Button, Icon, toast } from '@cerulean-works/ui';
	import { bucketCall, nameOf } from '#lib/storage.ts';
	import { count } from '#lib/utils.ts';
	import FormError from '../FormError.svelte';

	interface Props {
		open: boolean;
		org: string;
		bucket: string;
		/** Objects to delete. */
		keys: string[];
		/** Folders to delete with everything under them. */
		prefixes: string[];
		/** Once they're gone. */
		ondeleted: () => void;
	}

	let { open = $bindable(), org, bucket, keys, prefixes, ondeleted }: Props = $props();

	let pending = $state(false);
	let error = $state<string | null>(null);

	const title = $derived(
		keys.length + prefixes.length === 1
			? `Delete ${nameOf(keys[0] ?? prefixes[0])}${prefixes.length ? '/' : ''}?`
			: `Delete ${[
					keys.length && count(keys.length, 'object'),
					prefixes.length && count(prefixes.length, 'folder')
				]
					.filter(Boolean)
					.join(' and ')}?`
	);

	async function remove() {
		pending = true;
		error = null;
		try {
			const { deleted } = await bucketCall<{ deleted: number }>(org, bucket, 'delete', {
				keys,
				prefixes
			});
			toast.success(`Deleted ${count(deleted, 'object')}`);
			open = false;
			ondeleted();
		} catch (e) {
			error = (e as Error).message;
		} finally {
			pending = false;
		}
	}
</script>

<AlertDialog.Root bind:open onOpenChangeComplete={(o) => o || (error = null)}>
	<AlertDialog.Content class="sm:max-w-md">
		<AlertDialog.Header>
			<AlertDialog.Title class="break-all">{title}</AlertDialog.Title>
			<AlertDialog.Description>
				{prefixes.length
					? 'Folders are deleted with everything in them, up to 10,000 objects in all.'
					: 'Deleted objects are gone for everyone in the organization.'}
				There is no undo.
			</AlertDialog.Description>
		</AlertDialog.Header>
		<ul class="max-h-48 overflow-y-auto border-y border-divider py-1 text-body">
			{#each prefixes as prefix (prefix)}
				<li class="flex items-center gap-2 py-0.5">
					<Icon name="folder" class="flex-none text-muted-foreground" />
					<span class="truncate font-mono text-small">{prefix}</span>
				</li>
			{/each}
			{#each keys as key (key)}
				<li class="flex items-center gap-2 py-0.5">
					<Icon name="file" class="flex-none text-muted-foreground" />
					<span class="truncate font-mono text-small">{key}</span>
				</li>
			{/each}
		</ul>
		<FormError {error} />
		<AlertDialog.Footer>
			<AlertDialog.Cancel>Cancel</AlertDialog.Cancel>
			<Button variant="destructive" onclick={remove} {pending}>Delete</Button>
		</AlertDialog.Footer>
	</AlertDialog.Content>
</AlertDialog.Root>
