<script lang="ts">
	import {
		Button,
		ConfirmDialog,
		Dialog,
		FormError,
		Input,
		Label,
		Textarea,
		toast
	} from '@cerulean-works/ui';
	import { enhance, type SubmitFunction } from '$app/forms';
	import { page } from '$app/state';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { postAction } from '#lib/data/post-action.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { ProjectInfo, Visibility } from '#lib/types.ts';
	import { formText, projectNameError } from '#lib/utils.ts';
	import { entityHref } from '#lib/workspace/url.ts';
	import Message from './Message.svelte';

	interface Props {
		open: boolean;
		entity: string;
		/** The project to edit; creates one when omitted. */
		project?: ProjectInfo | null;
		/** Where the form is: a rename from the project's own page follows it to its new URL. */
		from?: 'project' | 'list';
	}

	let { open = $bindable(), entity, project = null, from = 'list' }: Props = $props();

	const mutation = new Mutation({
		validate: (form) => projectNameError(formText(form, 'name')),
		success: () => (project ? t('shell.projectSaved') : t('shell.projectCreated')),
		done: () => (open = false)
	});

	// Org admins edit everything; a member who created the project only its visibility (D118).
	const admin = $derived(page.data.shell?.access === 'admin');
	const creator = $derived(
		project?.created_by != null && project.created_by === page.data.shell?.me?.id
	);
	const editable = $derived(!project || admin);
	const publisher = $derived(admin || creator);

	// Live clients address their runs by project name, so Flock refuses to rename a
	// project while any of its runs is running.
	const locked = $derived(!!project?.active_run_count);
	const renamable = $derived(editable && !locked);
	const visibilities: { value: Visibility; label: string; hint: string }[] = $derived([
		{ value: 'private', label: t('shell.private'), hint: t('shell.privateHint', { org: entity }) },
		{
			value: 'public',
			label: t('shell.public'),
			hint: t('shell.publicHint')
		}
	]);
	let visibility = $derived<Visibility>(project?.visibility ?? 'private');

	// Making it public is confirmed first, then the whole form goes from the confirmation.
	let publishing = $state(false);
	let fields = $state<Record<string, string>>({});
	const submit: SubmitFunction = (input) => {
		const { formData, cancel } = input;
		// Sent only when changed: an untouched choice mustn't undo another admin's change, or
		// make a project private whose visibility this dialog never knew.
		if (formData.get('visibility') === (project?.visibility ?? 'private'))
			formData.delete('visibility');
		if (formData.get('issue_repo') === (project?.issue_repo ?? '')) formData.delete('issue_repo');
		// A new project has no runs to leak yet, so creating it public needs no confirmation.
		const going =
			!!project && project.visibility !== 'public' && formData.get('visibility') === 'public';
		if (!going || projectNameError(formText(formData, 'name'))) return mutation.enhance(input);
		cancel();
		fields = Object.fromEntries([...formData].map(([k, v]) => [k, String(v)]));
		publishing = true;
	};
</script>

<Dialog.Root bind:open onOpenChange={(o) => o || mutation.reset()}>
	<Dialog.Content class="sm:max-w-md">
		<Dialog.Header>
			<Dialog.Title>{project ? t('shell.editProject') : t('shell.newProject')}</Dialog.Title>
		</Dialog.Header>
		<form
			method="POST"
			action="{entityHref(entity)}?/{project ? 'update' : 'create'}"
			class="grid gap-4"
			use:enhance={submit}
		>
			{#if project}
				<input type="hidden" name="project" value={project.name} />
				<input type="hidden" name="from" value={from} />
			{/if}
			<div class="grid gap-2">
				<Label for="project-name">{t('common.name')}</Label>
				{#if !renamable}
					<!-- A disabled field isn't submitted: send the current name instead. -->
					<input type="hidden" name="name" value={project?.name} />
				{/if}
				<Input
					id="project-name"
					name={renamable ? 'name' : undefined}
					value={project?.name ?? ''}
					placeholder={t('shell.projectNameExample')}
					autocomplete="off"
					spellcheck="false"
					required
					maxlength={128}
					disabled={!renamable}
					aria-invalid={!!mutation.error}
				/>
				{#if !editable}
					<p class="text-small text-muted-foreground">
						{t('shell.projectAdminsOnly', { org: entity })}
					</p>
				{:else if locked}
					<p class="text-small text-muted-foreground">
						{t('shell.projectLocked', { n: project?.active_run_count ?? 0 })}
					</p>
				{/if}
			</div>
			<div class="grid gap-2">
				<Label for="project-description">
					<Message text={t('shell.descriptionOptional')}>
						{#snippet optional(inner)}<span class="font-normal text-muted-foreground">{inner}</span
							>{/snippet}
					</Message>
				</Label>
				<Textarea
					id="project-description"
					name="description"
					value={project?.description ?? ''}
					placeholder={t('shell.projectDescriptionExample')}
					rows={3}
					disabled={!editable}
				/>
			</div>
			{#if project && admin}
				<div class="grid gap-2">
					<Label for="project-issues">
						<Message text={t('shell.issueRepoOptional')}>
							{#snippet optional(inner)}<span class="font-normal text-muted-foreground"
									>{inner}</span
								>{/snippet}
						</Message>
					</Label>
					<Input
						id="project-issues"
						name="issue_repo"
						value={project.issue_repo ?? ''}
						placeholder={t('shell.issueRepoExample')}
						autocomplete="off"
						spellcheck="false"
					/>
					<p class="text-small text-muted-foreground">{t('shell.issueRepoHint')}</p>
				</div>
			{/if}
			<!-- Whoever creates a project may publish it, as its creator (D118). -->
			{#if !project || publisher}
				<fieldset class="grid gap-2">
					<legend class="mb-2 text-body leading-none font-medium">{t('shell.visibility')}</legend>
					{#each visibilities as v (v.value)}
						<label
							class="flex cursor-pointer items-start gap-3 rounded-lg border border-input px-3 py-2.5 has-checked:border-ring has-checked:bg-muted/60"
						>
							<input
								type="radio"
								name="visibility"
								value={v.value}
								bind:group={visibility}
								class="mt-0.5 accent-primary"
							/>
							<span class="grid gap-0.5">
								<span class="text-body font-medium">{v.label}</span>
								<span class="text-small text-muted-foreground">{v.hint}</span>
							</span>
						</label>
					{/each}
				</fieldset>
			{/if}
			<FormError error={mutation.error} />
			<Dialog.Footer>
				<Dialog.Close>{t('common.cancel')}</Dialog.Close>
				<Button variant="primary" type="submit" pending={mutation.pending}>
					{project ? t('common.save') : t('shell.createProject')}
				</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>

{#if project && publisher}
	<ConfirmDialog
		bind:open={publishing}
		title={t('shell.makePublicTitle', { name: project.name })}
		description={t('shell.makePublicBody')}
		confirmLabel={t('shell.makePublic')}
		danger
		onconfirm={async () => {
			await postAction(`${entityHref(entity)}?/update`, fields);
			toast.success(t('shell.nowPublic', { name: project.name }));
			open = false;
		}}
	/>
{/if}
