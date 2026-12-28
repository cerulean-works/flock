<script lang="ts">
	import { AlertDialog, Button, Icon, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { Scope } from '#lib/scope.ts';
	import { TRASH_DAYS, modelApi, modelCall, modelRef } from '#lib/models.ts';
	import ConfirmField from '../ConfirmField.svelte';
	import ItemFailures from '../ItemFailures.svelte';

	interface Props {
		open: boolean;
		scope: Scope;
		/** The models' names, two or more (one is DeleteModelDialog's). */
		names: readonly string[];
		/** Once done: the models deleted leave the list. */
		ondeleted: (names: string[]) => void | Promise<void>;
	}

	let { open = $bindable(), scope, names, ondeleted }: Props = $props();

	/** The names listed; the rest are counted. */
	const LISTED = 10;

	// Typing how many there are is the confirmation. Reset once the dialog has closed, so its
	// text stays put while it animates closed.
	const expected = $derived(String(names.length));
	let typed = $state('');
	let failures = $state<{ path: string; error: string | null }[]>([]);
	let pending = $state(false);

	function reset() {
		typed = '';
		failures = [];
	}

	// Models are deleted one request each, in turn; one refused leaves the rest going.
	async function remove() {
		pending = true;
		const done: string[] = [];
		const failed: { path: string; error: string | null }[] = [];
		for (const name of names) {
			try {
				await modelCall(modelApi(scope, name), { method: 'DELETE' });
				done.push(name);
			} catch (e) {
				failed.push({ path: name, error: (e as Error).message });
			}
		}
		failures = failed;
		try {
			await ondeleted(done);
		} finally {
			pending = false;
		}
		if (done.length) toast.success(t('models.deletedMany', { n: done.length }));
		if (!failed.length) open = false;
	}
</script>

<AlertDialog.Root
	bind:open={() => open, (o) => (open = pending ? true : o)}
	onOpenChangeComplete={(o) => o || reset()}
>
	<AlertDialog.Content class="sm:max-w-md">
		<AlertDialog.Header>
			<AlertDialog.Title>{t('models.deleteManyTitle', { n: names.length })}</AlertDialog.Title>
			<AlertDialog.Description>
				{t('models.deleteManyBody', { days: TRASH_DAYS })}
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
				<ItemFailures {failures} summary={t('models.notDeleted', { n: failures.length })} />
			{:else}
				<ul class="max-h-48 overflow-y-auto border-y border-divider py-1 text-body">
					{#each names.slice(0, LISTED) as name (name)}
						<li class="flex items-center gap-2 py-0.5">
							<Icon name="box" class="flex-none text-muted-foreground" />
							<span class="truncate font-mono text-small">{modelRef(scope, name)}</span>
						</li>
					{/each}
					{#if names.length > LISTED}
						<li class="py-0.5 text-muted-foreground">
							{t('models.andMore', { n: names.length - LISTED })}
						</li>
					{/if}
				</ul>
				<ConfirmField
					id="delete-models-confirm"
					text={expected}
					bind:value={typed}
					disabled={pending}
				/>
			{/if}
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
						{t('models.deleteMany', { n: names.length })}
					</Button>
				{/if}
			</AlertDialog.Footer>
		</form>
	</AlertDialog.Content>
</AlertDialog.Root>
