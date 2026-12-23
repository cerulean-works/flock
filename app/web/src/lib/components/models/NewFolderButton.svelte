<script lang="ts">
	import { Button, Input } from '@cerulean-works/ui';
	import { invalidateAll } from '$app/navigation';
	import { t } from '#lib/i18n/index.ts';
	import { modelCall, modelNameError, modelsApi } from '#lib/models.ts';
	import type { Scope } from '#lib/scope.ts';
	import AnchoredForm from '../AnchoredForm.svelte';

	// An empty folder of a scope's models (D158), which stays until it's deleted. The page reads
	// the listing again once it's made.
	interface Props {
		scope: Scope;
		/** The folder shown: empty for the scope's root. */
		path: string;
	}

	let { scope, path }: Props = $props();

	let open = $state(false);
	let button = $state<HTMLElement | null>(null);
	let name = $state('');
	let pending = $state(false);
	let error = $state<string | null>(null);

	async function create() {
		const target = name.trim();
		error = target.includes('/') ? t('models.oneFolderName') : modelNameError(target);
		if (error) return;
		pending = true;
		try {
			await modelCall(modelsApi(scope, '-/folders'), {
				method: 'POST',
				body: { path: path ? `${path}/${target}` : target }
			});
			open = false;
			await invalidateAll();
		} catch (err) {
			error = (err as Error).message;
		} finally {
			pending = false;
		}
	}
</script>

<Button
	variant={open ? 'quiet-on' : 'quiet'}
	size="bar"
	bind:ref={button}
	onclick={() => (open = !open)}
	icon="folder-plus"
>
	<span class="max-sm:sr-only">{t('models.newFolder')}</span>
</Button>
<AnchoredForm
	bind:open
	anchor={button}
	title={t('models.newFolder')}
	submit={t('models.createFolder')}
	{pending}
	{error}
	onsubmit={create}
	onclosed={() => {
		name = '';
		error = null;
	}}
>
	<Input
		bind:value={name}
		aria-label={t('common.name')}
		placeholder={t('common.name')}
		autocomplete="off"
		spellcheck="false"
		aria-invalid={!!error}
	/>
</AnchoredForm>
