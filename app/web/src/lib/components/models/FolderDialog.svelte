<script lang="ts">
	import { Button, Dialog, FormError, Input, Label, toast } from '@cerulean-works/ui';
	import { invalidateAll } from '$app/navigation';
	import { nameOf, parentOf } from '#lib/datasets.ts';
	import { t } from '#lib/i18n/index.ts';
	import { modelCall, modelNameError, modelsApi } from '#lib/models.ts';
	import { type Scope, scopeLabel } from '#lib/scope.ts';
	import AnchoredForm from '../AnchoredForm.svelte';
	import FolderPicker from '../FolderPicker.svelte';
	import ScopePicker from '../ScopePicker.svelte';

	// A model folder's row menu (D158): rename it, move it with its models (to another project
	// too, D166), or delete it once it's empty. A rename is one field, under the ⋯ menu.
	interface Props {
		open: boolean;
		action: 'rename' | 'move' | 'delete';
		/** The ⋯ menu a rename opens from. */
		anchor?: HTMLElement | null;
		scope: Scope;
		/** The folder's path. */
		path: string;
		/** How many models are under it. */
		models: number;
		/** The org's projects, for the Move scope picker. */
		projects?: readonly string[];
	}

	let {
		open = $bindable(),
		action,
		anchor = null,
		scope,
		path,
		models,
		projects = []
	}: Props = $props();

	let name = $derived(nameOf(path));
	let to = $derived(parentOf(path));
	let toProject = $derived(scope.project);
	let error = $state<string | null>(null);
	let pending = $state(false);
	/** Whether a rename is shown: kept while it closes, as the list clears its action at once. */
	let renaming = $state(false);
	$effect.pre(() => {
		if (open) renaming = action === 'rename';
	});

	const dest = $derived<Scope>({ org: scope.org, project: toProject });
	const target = $derived(to.trim().replace(/^\/+|\/+$/g, ''));
	const title = $derived.by(() => {
		const folder = { name: `${nameOf(path)}/` };
		if (action === 'rename') return t('models.renameNamed', folder);
		return action === 'move' ? t('models.moveFolder', folder) : t('models.deleteFolder', folder);
	});
	const WORDS = { rename: t('common.rename'), move: t('common.move'), delete: t('common.delete') };
	const picking = $derived(projects.length > 0 || scope.project !== null);

	function reset() {
		name = nameOf(path);
		to = parentOf(path);
		toProject = scope.project;
		error = null;
	}

	async function submit() {
		let body: { path: string; to: string; project?: string | null } | null = null;
		if (action !== 'delete') {
			const last = action === 'rename' ? name.trim() : nameOf(path);
			if (action === 'rename' && last.includes('/')) {
				error = t('models.oneFolderName');
				return;
			}
			const folder = action === 'rename' ? parentOf(path) : target;
			const newPath = folder ? `${folder}/${last}` : last;
			error = modelNameError(newPath);
			if (error) return;
			if (newPath === path && toProject === scope.project) {
				error = action === 'rename' ? t('models.enterNewName') : t('models.alreadyHere');
				return;
			}
			body = { path, to: newPath, ...(toProject !== scope.project ? { project: toProject } : {}) };
		}
		error = null;
		pending = true;
		try {
			if (!body) {
				await modelCall(modelsApi(scope, '-/folders', { path }), { method: 'DELETE' });
				toast.success(t('common.deleted', { name: `${nameOf(path)}/` }));
			} else {
				await modelCall(modelsApi(scope, '-/folders'), { method: 'PATCH', body });
				const project = body.project === undefined ? null : scopeLabel(toProject);
				toast.success(
					action === 'rename'
						? t('models.renamedTo', { name: body.to })
						: t('models.folderMoved', { to: body.to, project })
				);
			}
			open = false;
			await invalidateAll();
		} catch (e) {
			error = (e as Error).message;
		} finally {
			pending = false;
		}
	}
</script>

{#if renaming}
	<AnchoredForm
		bind:open
		{anchor}
		title={t('models.renameNamed', { name: `${nameOf(path)}/` })}
		submit={t('common.rename')}
		{pending}
		{error}
		onsubmit={submit}
		onclosed={reset}
	>
		<Input
			bind:value={name}
			aria-label={t('models.newName')}
			autocomplete="off"
			spellcheck="false"
			disabled={pending}
			aria-invalid={!!error}
		/>
		{#snippet note()}
			{#if models}{t('models.folderMoves')}{/if}
		{/snippet}
	</AnchoredForm>
{:else}
	<Dialog.Root
		bind:open={() => open, (o) => (open = pending ? true : o)}
		onOpenChangeComplete={(o) => o || reset()}
	>
		<Dialog.Content class="sm:max-w-md" showCloseButton={!pending}>
			<Dialog.Header>
				<Dialog.Title class="break-all">
					{title}
				</Dialog.Title>
				{#if action === 'delete'}
					<Dialog.Description>
						{models ? t('models.folderNotEmpty') : t('models.folderEmpty')}
					</Dialog.Description>
				{:else if models}
					<Dialog.Description>
						{t('models.folderMoves')}
					</Dialog.Description>
				{/if}
			</Dialog.Header>
			<form
				class="grid gap-4"
				onsubmit={(e) => {
					e.preventDefault();
					void submit();
				}}
			>
				{#if action === 'move'}
					{#if picking}
						<div class="grid gap-2">
							<Label for="move-folder-scope">{t('common.project')}</Label>
							<ScopePicker
								id="move-folder-scope"
								bind:value={toProject}
								{projects}
								disabled={pending}
							/>
						</div>
					{/if}
					<div class="grid gap-2">
						<Label for="move-folder-to">{t('models.intoFolder')}</Label>
						<FolderPicker
							id="move-folder-to"
							bind:value={to}
							scope={dest}
							kind="model"
							exclude={(p) =>
								toProject === scope.project && (p === path || p.startsWith(`${path}/`))}
							disabled={pending}
						/>
					</div>
				{/if}
				<FormError {error} />
				<Dialog.Footer>
					<Button type="button" variant="outline" disabled={pending} onclick={() => (open = false)}>
						{t('common.cancel')}
					</Button>
					<Button
						type="submit"
						variant={action === 'delete' ? 'destructive' : 'primary'}
						disabled={pending || (action === 'delete' && models > 0)}
						{pending}
					>
						{WORDS[action]}
					</Button>
				</Dialog.Footer>
			</form>
		</Dialog.Content>
	</Dialog.Root>
{/if}
