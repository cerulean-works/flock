<script lang="ts">
	import { Input, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { Scope } from '#lib/scope.ts';
	import { goto } from '$app/navigation';
	import { modelApi, modelCall, modelNameError, modelsHref } from '#lib/models.ts';
	import AnchoredForm from '../AnchoredForm.svelte';

	interface Props {
		open: boolean;
		/** The ⋯ menu it opens from. */
		anchor?: HTMLElement | null;
		scope: Scope;
		/** The model's name now. */
		name: string;
		/** Once renamed, in place of opening the model's new page (the list's row menu). */
		onrenamed?: (to: string) => void | Promise<void>;
	}

	let { open = $bindable(), anchor = null, scope, name, onrenamed }: Props = $props();

	// Reset once the form has closed, so its text stays put while it animates closed.
	let to = $derived(name);
	let error = $state<string | null>(null);
	let pending = $state(false);

	async function submit() {
		const target = to.trim();
		// Unchanged: nothing to do.
		if (target === name) {
			open = false;
			return;
		}
		const invalid = modelNameError(target);
		if (invalid) {
			error = invalid;
			return;
		}
		error = null;
		pending = true;
		try {
			await modelCall(modelApi(scope, name), { method: 'PATCH', body: { name: target } });
			toast.success(t('models.renamedTo', { name: target }));
			open = false;
			if (onrenamed) await onrenamed(target);
			else await goto(modelsHref(scope, target), { replace: true });
		} catch (e) {
			error = (e as Error).message;
		} finally {
			pending = false;
		}
	}
</script>

<AnchoredForm
	bind:open
	{anchor}
	title={t('models.renameNamed', { name })}
	submit={t('common.rename')}
	{pending}
	{error}
	onsubmit={submit}
	onclosed={() => {
		to = name;
		error = null;
	}}
>
	<Input
		aria-label={t('models.newName')}
		placeholder={t('models.nameExample')}
		class="font-mono text-large sm:text-body"
		bind:value={to}
		disabled={pending}
		autocomplete="off"
		spellcheck="false"
		aria-invalid={!!error}
	/>
	{#snippet note()}
		{t('models.renameNote')}
	{/snippet}
</AnchoredForm>
