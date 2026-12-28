<script lang="ts">
	import { Button, Dialog, FormError, toast } from '@cerulean-works/ui';
	import { invalidateAll } from '$app/navigation';
	import { t } from '#lib/i18n/index.ts';
	import { modelCall, modelsApi } from '#lib/models.ts';
	import type { ModelTrashEntry } from '#lib/types.ts';

	interface Props {
		open: boolean;
		org: string;
		entry: ModelTrashEntry | null;
	}

	let { open = $bindable(), org, entry }: Props = $props();

	// Reset once the dialog has closed, so its text stays put while it animates closed.
	let error = $state<string | null>(null);
	let pending = $state(false);

	const label = $derived(
		!entry ? '' : entry.kind === 'model' ? entry.model : `${entry.model}@${entry.number}`
	);

	async function restore() {
		if (!entry) return;
		error = null;
		pending = true;
		try {
			const kind = entry.kind === 'model' ? 'models' : 'versions';
			await modelCall(modelsApi(org, `-/trash/${kind}/${entry.id}/restore`), {
				method: 'POST',
				body: {}
			});
			toast.success(t('models.restored', { name: label }));
			open = false;
			await invalidateAll();
		} catch (e) {
			error = (e as Error).message;
		} finally {
			pending = false;
		}
	}
</script>

<Dialog.Root
	bind:open={() => open, (o) => (open = pending ? true : o)}
	onOpenChangeComplete={(o) => o || (error = null)}
>
	<Dialog.Content
		class="sm:max-w-lg"
		showCloseButton={!pending}
		escapeKeydownBehavior={pending ? 'ignore' : 'close'}
		interactOutsideBehavior={pending ? 'ignore' : 'close'}
	>
		<Dialog.Header>
			<Dialog.Title>{t('models.restoreTitle', { name: label })}</Dialog.Title>
			<Dialog.Description>
				{#if entry?.kind === 'model'}
					{t('models.restoreModelBody', { n: entry.versions })}
				{:else if entry}
					{t('models.restoreVersionBody', {
						version: entry.number,
						tags: entry.tags.join(', ')
					})}
				{/if}
			</Dialog.Description>
		</Dialog.Header>
		<form
			class="grid gap-4"
			onsubmit={(e) => {
				e.preventDefault();
				void restore();
			}}
		>
			<FormError {error} />
			<Dialog.Footer>
				<Button type="button" variant="outline" disabled={pending} onclick={() => (open = false)}>
					{t('common.cancel')}
				</Button>
				<Button variant="primary" type="submit" {pending}>{t('common.restore')}</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
