<script lang="ts">
	import { AlertDialog, Button, FormError, Icon, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { bucketCall, nameOf } from '#lib/storage.ts';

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
			? t('models.deleteTitle', {
					name: `${nameOf(keys[0] ?? prefixes[0])}${prefixes.length ? '/' : ''}`
				})
			: t('storage.deleteManyTitle', { objects: keys.length, folders: prefixes.length })
	);

	async function remove() {
		pending = true;
		error = null;
		try {
			const { deleted } = await bucketCall<{ deleted: number }>(org, bucket, 'delete', {
				keys,
				prefixes
			});
			toast.success(t('storage.objectsDeleted', { n: deleted }));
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
				{prefixes.length ? t('storage.deleteFoldersBody') : t('storage.deleteObjectsBody')}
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
			<AlertDialog.Cancel>{t('common.cancel')}</AlertDialog.Cancel>
			<Button variant="destructive" onclick={remove} {pending}>{t('common.delete')}</Button>
		</AlertDialog.Footer>
	</AlertDialog.Content>
</AlertDialog.Root>
