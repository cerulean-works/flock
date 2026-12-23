<script lang="ts">
	import { Button, Dialog, FormError, Input, Label, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { goto } from '$app/navigation';
	import {
		datasetCall,
		datasetRef,
		datasetsApi,
		nameOf,
		parentOf,
		pathError,
		refHref
	} from '#lib/datasets.ts';
	import { forkPath } from '#lib/forks.ts';
	import type { Scope } from '#lib/scope.ts';
	import ScopePicker from '../ScopePicker.svelte';
	import DatasetPicker from './DatasetPicker.svelte';
	import VersionSelect from './VersionSelect.svelte';

	interface Props {
		open: boolean;
		/** The dataset's scope. */
		scope: Scope;
		/** The dataset to fork. */
		path: string;
		/** The version to fork: the one shown on its page, or null for the latest. */
		version?: number | null;
		/** The org's projects: a fork may go to another scope (023 with 022). */
		projects?: readonly string[];
	}

	let { open = $bindable(), scope, path, version = null, projects = [] }: Props = $props();

	let toFolder = $derived(parentOf(forkPath(path)));
	let toName = $derived(nameOf(forkPath(path)));
	/** Where the fork goes: the dataset's own scope unless another is picked. */
	let toProject = $derived(scope.project);
	const picking = $derived(projects.length > 0 || scope.project !== null);
	const dest = $derived<Scope>({ org: scope.org, project: toProject });
	let at = $derived(version === null ? '' : String(version));
	let error = $state<string | null>(null);
	let pending = $state(false);

	async function submit() {
		const name = toName.trim();
		const target = [toFolder, name]
			.filter(Boolean)
			.join('/')
			.replace(/^\/+|\/+$/g, '');
		const invalid = !name
			? t('datasets.nameFork')
			: toProject === scope.project && target === path
				? t('datasets.forkElsewhere')
				: pathError(target);
		if (invalid) {
			error = invalid;
			return;
		}
		error = null;
		pending = true;
		try {
			// Both by their names across scopes (`project:path` for a project's).
			const made = await datasetCall<{ path: string }>(datasetsApi(scope.org, 'fork'), {
				method: 'POST',
				body: {
					path: datasetRef(scope, path),
					version: at.trim() || null,
					to: datasetRef({ org: scope.org, project: toProject }, target)
				}
			});
			toast.success(t('datasets.forkedTo', { path: made.path }));
			open = false;
			await goto(refHref(scope.org, made.path));
		} catch (e) {
			error = (e as Error).message;
		} finally {
			pending = false;
		}
	}
</script>

<Dialog.Root
	bind:open={() => open, (o) => (open = pending ? true : o)}
	onOpenChangeComplete={(o) => {
		if (o) return;
		toFolder = parentOf(forkPath(path));
		toName = nameOf(forkPath(path));
		toProject = scope.project;
		at = version === null ? '' : String(version);
		error = null;
	}}
>
	<Dialog.Content class="sm:max-w-lg" showCloseButton={!pending}>
		<Dialog.Header>
			<Dialog.Title class="break-all">{t('datasets.forkPath', { path })}</Dialog.Title>
			<Dialog.Description>
				{t('datasets.forkHint', { path })}
			</Dialog.Description>
		</Dialog.Header>
		<form
			class="grid gap-4"
			onsubmit={(e) => {
				e.preventDefault();
				void submit();
			}}
		>
			<div class="grid gap-2">
				<Label for="fork-version">{t('common.version')}</Label>
				<VersionSelect id="fork-version" {scope} {path} bind:value={at} disabled={pending} />
			</div>
			{#if picking}
				<div class="grid gap-2">
					<Label for="fork-scope">{t('common.project')}</Label>
					<ScopePicker id="fork-scope" bind:value={toProject} {projects} disabled={pending} />
				</div>
			{/if}
			<div class="grid gap-4 sm:grid-cols-2">
				<div class="grid gap-2">
					<Label>{t('datasets.inFolder')}</Label>
					<DatasetPicker
						scope={dest}
						pick="folder"
						aria-label={t('datasets.inFolder')}
						bind:value={toFolder}
						disabled={pending}
					/>
				</div>
				<div class="grid gap-2">
					<Label for="fork-name">{t('common.name')}</Label>
					<Input
						id="fork-name"
						class="font-mono text-body"
						bind:value={toName}
						disabled={pending}
						autocomplete="off"
						spellcheck="false"
					/>
				</div>
			</div>
			<FormError {error} />
			<Dialog.Footer>
				<Button type="button" variant="outline" disabled={pending} onclick={() => (open = false)}>
					{t('common.cancel')}
				</Button>
				<Button variant="primary" type="submit" {pending}>{t('datasets.fork')}</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
