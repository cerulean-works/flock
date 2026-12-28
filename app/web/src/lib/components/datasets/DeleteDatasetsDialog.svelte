<script lang="ts">
	import { AlertDialog, Button, FormError, Icon, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { Scope } from '#lib/scope.ts';
	import {
		DatasetError,
		TRASH_DAYS,
		type DatasetItem,
		datasetCall,
		datasetsApi,
		itemName,
		itemPath
	} from '#lib/datasets.ts';
	import type { DeleteResult } from '#lib/types.ts';
	import ConfirmField from '../ConfirmField.svelte';
	import CodeSample from '../CodeSample.svelte';
	import ItemFailures from '../ItemFailures.svelte';

	interface Props {
		open: boolean;
		scope: Scope;
		items: readonly DatasetItem[];
		/** Once the request answered: the items deleted leave the list. */
		ondeleted: (results: DeleteResult[]) => void | Promise<void>;
	}

	let { open = $bindable(), scope, items, ondeleted }: Props = $props();

	/** The names listed; the rest are counted. */
	const LISTED = 10;

	// One item is confirmed by its path, several by how many there are (D132). Reset once the
	// dialog has closed, so its text stays put while it animates closed.
	const expected = $derived(items.length === 1 ? items[0].path : String(items.length));
	let typed = $state('');
	let error = $state<string | null>(null);
	let command = $state<string | null>(null);
	let failures = $state<DeleteResult[]>([]);
	let pending = $state(false);

	function reset() {
		typed = '';
		error = null;
		command = null;
		failures = [];
	}

	/** The one item's name; several are counted. */
	const name = $derived(items.length === 1 ? itemName(items[0]) : undefined);

	async function remove() {
		pending = true;
		error = null;
		command = null;
		try {
			const { results } = await datasetCall<{ results: DeleteResult[] }>(
				datasetsApi(scope, 'delete'),
				{ method: 'POST', body: { paths: items.map((i) => i.path) } }
			);
			const deleted = results.filter((r) => r.deleted).length;
			failures = results.filter((r) => !r.deleted);
			await ondeleted(results);
			if (deleted) toast.success(t('datasets.deletedItems', { n: deleted, name }));
			if (!failures.length) open = false;
		} catch (e) {
			error = (e as Error).message;
			command =
				e instanceof DatasetError && typeof e.body.command === 'string' ? e.body.command : null;
		} finally {
			pending = false;
		}
	}
</script>

<AlertDialog.Root
	bind:open={() => open, (o) => (open = pending ? true : o)}
	onOpenChangeComplete={(o) => o || reset()}
>
	<AlertDialog.Content class="sm:max-w-md">
		<AlertDialog.Header>
			<AlertDialog.Title class="break-all"
				>{t('datasets.deleteAsk', { n: items.length, name })}</AlertDialog.Title
			>
			<AlertDialog.Description>
				{#if items.some((i) => i.folder)}
					{t('datasets.foldersWhole')}
				{/if}
				{t('datasets.restorable', { n: items.length, days: TRASH_DAYS })}
			</AlertDialog.Description>
		</AlertDialog.Header>
		<form
			class="grid gap-4"
			onsubmit={(e) => {
				e.preventDefault();
				if (typed === expected && !failures.length) void remove();
			}}
		>
			{#if failures.length}
				<ItemFailures {failures} summary={t('datasets.notDeleted', { n: failures.length })} />
			{:else}
				{#if items.length > 1}
					<ul class="max-h-48 overflow-y-auto border-y border-divider py-1 text-body">
						{#each items.slice(0, LISTED) as item (item.path)}
							<li class="flex items-center gap-2 py-0.5">
								{#if item.folder}
									<Icon name="folder" class="flex-none text-muted-foreground" />
								{:else}
									<Icon name="database" class="flex-none text-muted-foreground" />
								{/if}
								<span class="truncate font-mono text-small">{itemPath(item)}</span>
							</li>
						{/each}
						{#if items.length > LISTED}
							<li class="py-0.5 text-muted-foreground">
								{t('datasets.andMore', { n: items.length - LISTED })}
							</li>
						{/if}
					</ul>
				{/if}
				<ConfirmField
					id="delete-datasets-confirm"
					text={expected}
					bind:value={typed}
					disabled={pending}
				/>
			{/if}
			<FormError {error} />
			{#if command}<CodeSample code={command} lang="bash" />{/if}
			<AlertDialog.Footer>
				{#if failures.length}
					<Button variant="primary" type="button" onclick={() => (open = false)}
						>{t('common.close')}</Button
					>
				{:else}
					<AlertDialog.Cancel disabled={pending}>{t('common.cancel')}</AlertDialog.Cancel>
					<Button
						type="submit"
						variant="destructive"
						disabled={typed !== expected || pending}
						{pending}
					>
						{items.length !== 1
							? t('datasets.deleteItems', { n: items.length })
							: items[0].folder
								? t('datasets.deleteFolder')
								: t('datasets.deleteDataset')}
					</Button>
				{/if}
			</AlertDialog.Footer>
		</form>
	</AlertDialog.Content>
</AlertDialog.Root>
