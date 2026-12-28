<script lang="ts">
	import { AlertDialog, Button, Checkbox, FormError, Label } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { enhance } from '$app/forms';
	import type { ResolvedPathname } from '$app/types';
	import { Mutation, refusal } from '#lib/data/mutation.svelte.ts';
	import { LIVE_STATES } from '#lib/types.ts';
	import { getWorkspace } from '#lib/workspace/workspace.svelte.ts';
	import Message from './Message.svelte';

	interface Props {
		/** Where to go once the runs are deleted, rather than reload this page. */
		leave?: () => ResolvedPathname;
	}

	let { leave }: Props = $props();

	const ws = getWorkspace();

	let open = $derived(ws.dialog?.kind === 'delete');
	const ids = $derived(ws.dialog?.kind === 'delete' ? ws.dialog.ids : []);
	const rows = $derived(ws.rowsOf(ids));
	const live = $derived(rows.filter((r) => LIVE_STATES.has(ws.stateOf(r))).length);
	let force = $derived.by(() => {
		void ws.dialog;
		return false;
	});

	const nameOf = (id: string) => ws.page.runs.find((r) => r.id === id)?.name ?? id;

	const mutation = new Mutation<{ count: number }>({
		runs: true,
		submit: () => ids.forEach((id) => ws.removing.add(id)),
		leave: () => leave?.(),
		success: ({ count }) => t('runs.deleted', { n: count }),
		done: () => {
			for (const id of ids) ws.selected.delete(id);
			open = false;
		}
	});
</script>

<AlertDialog.Root
	bind:open
	onOpenChangeComplete={(o) => {
		if (o) return;
		ws.dialog = null;
		mutation.reset();
	}}
>
	<AlertDialog.Content class="sm:max-w-md">
		<AlertDialog.Header>
			<AlertDialog.Title>
				{t('runs.deleteTitle', { n: ids.length, name: nameOf(ids[0]) })}
			</AlertDialog.Title>
			<AlertDialog.Description>
				{t('runs.deleteDescription', { n: ids.length })}
			</AlertDialog.Description>
		</AlertDialog.Header>
		<form method="POST" action="?/delete" class="grid gap-4" use:enhance={mutation.enhance}>
			{#each ids as id (id)}
				<input type="hidden" name="run" value={id} />
			{/each}
			{#if live}
				<div class="flex items-start gap-2.5">
					<Checkbox id="delete-runs-force" name="force" bind:checked={force} class="mt-0.5" />
					<Label for="delete-runs-force" class="block leading-snug font-normal">
						<Message text={t('runs.deleteLive', { live, total: ids.length })}>
							{#snippet note(inner)}<span class="text-muted-foreground">{inner}</span>{/snippet}
						</Message>
					</Label>
				</div>
			{/if}
			<FormError error={refusal(mutation.error, mutation.ids, nameOf)} />
			<AlertDialog.Footer>
				<AlertDialog.Cancel>{t('common.cancel')}</AlertDialog.Cancel>
				<Button
					type="submit"
					variant="destructive"
					disabled={(live > 0 && !force) || mutation.pending}
					pending={mutation.pending}
				>
					{t('runs.delete', { n: ids.length })}
				</Button>
			</AlertDialog.Footer>
		</form>
	</AlertDialog.Content>
</AlertDialog.Root>
