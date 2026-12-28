<script lang="ts">
	import { AlertDialog, Button, Checkbox, FormError, Label } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { OrgInfo } from '#lib/types.ts';
	import ConfirmField from './ConfirmField.svelte';

	let { open = $bindable(), org }: { open: boolean; org: OrgInfo } = $props();

	const mutation = new Mutation({ success: () => t('common.deleted', { name: org.display_name }) });

	const [before, after] = t('settings.typeIdToConfirm').split(' <text>');

	// Typing its ID (unique, where display names may not be) is the confirmation; reset whenever
	// the dialog opens.
	let typed = $derived.by(() => {
		void open;
		return '';
	});
	let force = $derived.by(() => {
		void open;
		return false;
	});
	// Flock refuses while runs are running, naming them: only then is `force` offered.
	const active = $derived(mutation.ids.length);
	const ready = $derived(typed === org.name && (!active || force));
</script>

<AlertDialog.Root bind:open onOpenChange={(o) => o || mutation.reset()}>
	<AlertDialog.Content class="sm:max-w-md">
		<AlertDialog.Header>
			<AlertDialog.Title
				>{t('settings.deleteOrgTitle', { org: org.display_name })}</AlertDialog.Title
			>
			<AlertDialog.Description>
				{#if org.project_count}
					{t('settings.deleteOrgProjects', { n: org.project_count })}
				{:else}
					{t('settings.deleteOrgEmpty')}
				{/if}
			</AlertDialog.Description>
		</AlertDialog.Header>
		<form method="POST" action="?/delete" class="grid gap-4" use:enhance={mutation.enhance}>
			<ConfirmField id="delete-org-name" text={org.name} bind:value={typed} {before} {after} />
			{#if active}
				<div class="flex items-start gap-2.5">
					<Checkbox id="delete-org-force" name="force" bind:checked={force} class="mt-0.5" />
					<Label for="delete-org-force" class="block leading-snug font-normal">
						{t('settings.deleteRunning', { n: active })}
						<span class="text-muted-foreground"
							>{t('settings.deleteRunningNote', { n: active })}</span
						>
					</Label>
				</div>
			{:else}
				<FormError error={mutation.error} />
			{/if}
			<AlertDialog.Footer>
				<AlertDialog.Cancel>{t('common.cancel')}</AlertDialog.Cancel>
				<Button
					type="submit"
					variant="destructive"
					disabled={!ready || mutation.pending}
					pending={mutation.pending}
				>
					{t('settings.deleteOrg')}
				</Button>
			</AlertDialog.Footer>
		</form>
	</AlertDialog.Content>
</AlertDialog.Root>
