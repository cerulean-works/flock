<script lang="ts">
	import { Button, Dialog, Input, Label, toast } from '@cerulean-works/ui';
	import { invalidateAll } from '$app/navigation';
	import { DatasetError, datasetCall, datasetsApi, pathError } from '#lib/datasets.ts';
	import type { TrashEntry } from '#lib/types.ts';
	import FormError from '../FormError.svelte';

	interface Props {
		open: boolean;
		org: string;
		entry: TrashEntry | null;
	}

	let { open = $bindable(), org, entry }: Props = $props();

	// Reset once the dialog has closed, so its text stays put while it animates closed.
	/** Something now exists at the old path: the dialog asks for another one. */
	let taken = $state(false);
	const suggested = () => (entry ? `${entry.path}-restored` : '');
	let to = $derived(suggested());
	let error = $state<string | null>(null);

	function reset() {
		taken = false;
		to = suggested();
		error = null;
	}
	let pending = $state(false);

	async function restore() {
		if (!entry) return;
		const target = taken ? to.trim() : null;
		if (target !== null) {
			const invalid = pathError(target);
			if (invalid) {
				error = invalid;
				return;
			}
		}
		error = null;
		pending = true;
		try {
			const done = await datasetCall<{ path: string }>(
				datasetsApi({ org, project: entry.project ?? null }, `trash/${entry.id}/restore`),
				{ method: 'POST', body: target === null ? {} : { to: target } }
			);
			toast.success(`Restored ${done.path}`);
			open = false;
			await invalidateAll();
		} catch (e) {
			if (e instanceof DatasetError && e.status === 409 && e.body.taken && !taken) taken = true;
			else error = (e as Error).message;
		} finally {
			pending = false;
		}
	}
</script>

<Dialog.Root
	bind:open={() => open, (o) => (open = pending ? true : o)}
	onOpenChangeComplete={(o) => o || reset()}
>
	<Dialog.Content
		class="sm:max-w-lg"
		showCloseButton={!pending}
		escapeKeydownBehavior={pending ? 'ignore' : 'close'}
		interactOutsideBehavior={pending ? 'ignore' : 'close'}
	>
		<Dialog.Header>
			<Dialog.Title>Restore {entry?.path}?</Dialog.Title>
			<Dialog.Description>
				{#if taken}
					Something already exists at {entry?.path}. Restore it to another path.
				{:else}
					It goes back to {entry?.path}{entry?.project ? ` in ${entry.project}` : ''}
					{entry?.kind === 'folder' ? 'with everything in it' : 'with all its versions'}.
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
			{#if taken}
				<div class="grid gap-2">
					<Label for="restore-path">Path</Label>
					<Input
						id="restore-path"
						class="font-mono text-body"
						bind:value={to}
						disabled={pending}
						autocomplete="off"
						spellcheck="false"
					/>
				</div>
			{/if}
			<FormError {error} />
			<Dialog.Footer>
				<Button type="button" variant="outline" disabled={pending} onclick={() => (open = false)}>
					Cancel
				</Button>
				<Button variant="primary" type="submit" {pending}>Restore</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
