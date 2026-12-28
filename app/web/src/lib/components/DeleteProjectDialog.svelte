<script lang="ts">
	import { AlertDialog, Button, Checkbox, FormError, Icon, Label, hint } from '@cerulean-works/ui';
	import { enhance, type SubmitFunction } from '$app/forms';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { datasetsHref } from '#lib/datasets.ts';
	import { t } from '#lib/i18n/index.ts';
	import { modelsHref } from '#lib/models.ts';
	import type { ProjectInfo, ProjectStorage } from '#lib/types.ts';
	import { bytes } from '#lib/utils.ts';
	import { entityHref } from '#lib/workspace/url.ts';
	import ConfirmField from './ConfirmField.svelte';
	import Message from './Message.svelte';

	interface Props {
		open: boolean;
		entity: string;
		project: ProjectInfo;
		/** Deleting from the project's own page goes back to the entity's projects. */
		from?: 'project' | 'list';
	}

	let { open = $bindable(), entity, project, from = 'list' }: Props = $props();

	const mutation = new Mutation({
		success: () => t('common.deleted', { name: project.name }),
		done: () => (open = false)
	});

	// Typing the name is the confirmation; reset whenever the dialog opens.
	let typed = $derived.by(() => {
		void open;
		return '';
	});
	let force = $derived.by(() => {
		void open;
		return false;
	});
	// With datasets or models to lose, confirming first lists them on a second screen.
	let step = $derived.by<'confirm' | 'review'>(() => {
		void open;
		return 'confirm';
	});
	const active = $derived(project.active_run_count);

	// What goes with the project (D167): its datasets and models, read when the dialog opens.
	// If the read fails, the dialog says nothing of them.
	let storage = $state<ProjectStorage | null>(null);
	$effect(() => {
		if (!open) return;
		let live = true;
		storage = null;
		const url = `/api/projects/${encodeURIComponent(entity)}/${encodeURIComponent(project.name)}/storage`;
		fetch(url)
			.then((res) => (res.ok ? (res.json() as Promise<ProjectStorage>) : null))
			.then((found) => {
				if (live) storage = found;
			})
			.catch(() => {});
		return () => {
			live = false;
		};
	});
	const scope = $derived({ org: entity, project: project.name });
	const ready = $derived(typed === project.name && (!active || force));
	const items = $derived(storage?.items ?? []);
	// Enter in the name field submits the form too: with things to lose, that only moves on to
	// the list, and deleting takes the list's own button.
	const submit: SubmitFunction = (input) => {
		if (items.length && !reviewing) {
			input.cancel();
			if (ready) step = 'review';
			return;
		}
		return mutation.enhance(input);
	};
	const reviewing = $derived(step === 'review' && items.length > 0);
</script>

<AlertDialog.Root bind:open onOpenChange={(o) => o || mutation.reset()}>
	<AlertDialog.Content class="sm:max-w-md">
		{#if reviewing}
			<AlertDialog.Header>
				<AlertDialog.Title>{t('shell.goWith', { name: project.name })}</AlertDialog.Title>
				<AlertDialog.Description>
					{t('shell.goWithBody', { n: items.length, size: bytes(storage?.bytes ?? 0) })}
				</AlertDialog.Description>
			</AlertDialog.Header>
			<ul
				class="-mx-1 max-h-72 overflow-y-auto rounded-md border border-divider"
				aria-label={t('shell.goWithList')}
			>
				{#each items as item (`${item.kind}/${item.path}`)}
					<li
						class="flex items-center gap-2.5 border-b border-divider px-3 py-2 text-body last:border-0"
					>
						<Icon
							name={item.kind === 'dataset' ? 'database' : 'box'}
							size="sm"
							class="flex-none text-faint"
							aria-label={item.kind === 'dataset' ? t('shell.dataset') : t('shell.model')}
						/>
						<span class="min-w-0 flex-1 truncate font-mono text-small" {@attach hint(item.path)}
							>{item.path}</span
						>
						<span class="flex-none text-small text-muted-foreground tabular-nums"
							>{bytes(item.bytes)}</span
						>
					</li>
				{/each}
			</ul>
		{/if}
		<AlertDialog.Header class={reviewing ? 'hidden' : undefined}>
			<AlertDialog.Title>{t('shell.deleteNamed', { name: project.name })}</AlertDialog.Title>
			<AlertDialog.Description>
				{#if project.run_count}
					{t('shell.deletesRuns', { n: project.run_count })}
				{:else}
					{t('shell.deletesNoRuns')}
				{/if}
			</AlertDialog.Description>
			{#if storage && (storage.datasets || storage.models)}
				<p class="text-body text-muted-foreground" role="status">
					<Message
						text={t('shell.deletesStorage', {
							datasets: storage.datasets,
							models: storage.models,
							size: bytes(storage.bytes)
						})}
					>
						{#snippet datasets(inner)}<a
								class="text-link underline-offset-3 hover:underline"
								href={datasetsHref(scope)}>{inner}</a
							>{/snippet}
						{#snippet models(inner)}<a
								class="text-link underline-offset-3 hover:underline"
								href={modelsHref(scope)}>{inner}</a
							>{/snippet}
					</Message>
				</p>
			{/if}
		</AlertDialog.Header>
		<form
			method="POST"
			action="{entityHref(entity)}?/delete"
			class="grid gap-4"
			use:enhance={submit}
		>
			<input type="hidden" name="project" value={project.name} />
			<input type="hidden" name="from" value={from} />
			<div class={['grid gap-4', reviewing && 'hidden']}>
				<ConfirmField id="delete-project-name" text={project.name} bind:value={typed} />
				{#if active}
					<div class="flex items-start gap-2.5">
						<Checkbox id="delete-project-force" name="force" bind:checked={force} class="mt-0.5" />
						<Label for="delete-project-force" class="block leading-snug font-normal">
							<Message text={t('shell.deleteRunning', { n: active })}>
								{#snippet aside(inner)}<span class="text-muted-foreground">{inner}</span>{/snippet}
							</Message>
						</Label>
					</div>
				{/if}
			</div>
			<FormError error={mutation.error} />
			<AlertDialog.Footer>
				{#if reviewing}
					<Button type="button" variant="outline" onclick={() => (step = 'confirm')}
						>{t('common.back')}</Button
					>
				{:else}
					<AlertDialog.Cancel>{t('common.cancel')}</AlertDialog.Cancel>
				{/if}
				{#if items.length && !reviewing}
					<Button
						type="button"
						variant="destructive"
						disabled={!ready}
						onclick={() => (step = 'review')}
					>
						{t('shell.continue')}
					</Button>
				{:else}
					<Button
						type="submit"
						variant="destructive"
						disabled={!ready || mutation.pending}
						pending={mutation.pending}
					>
						{items.length
							? t('shell.deleteProjectAnd', { n: items.length })
							: t('shell.deleteProject')}
					</Button>
				{/if}
			</AlertDialog.Footer>
		</form>
	</AlertDialog.Content>
</AlertDialog.Root>
