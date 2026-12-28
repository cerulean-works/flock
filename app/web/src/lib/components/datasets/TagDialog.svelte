<script lang="ts">
	import { Input, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { Scope } from '#lib/scope.ts';
	import { DatasetError, datasetCall, datasetsApi, tagError } from '#lib/datasets.ts';
	import AnchoredForm from '../AnchoredForm.svelte';

	interface Props {
		open: boolean;
		/** The ⋯ menu it opens from. */
		anchor?: HTMLElement | null;
		scope: Scope;
		path: string;
		/** The version to tag. */
		version: number;
		/** Called once the tag is on the version. */
		ontagged: () => void;
	}

	let { open = $bindable(), anchor = null, scope, path, version, ontagged }: Props = $props();

	// Reset once the form has closed, so its text stays put while it animates closed.
	let name = $state('');
	let error = $state<string | null>(null);
	let pending = $state(false);
	/** The version the name is already on, when it is: the form then offers to move it. */
	let taken = $state<number | null>(null);

	function reset() {
		name = '';
		error = null;
		taken = null;
	}

	async function submit(move: boolean) {
		const invalid = tagError(name);
		if (invalid) {
			error = invalid;
			return;
		}
		error = null;
		pending = true;
		try {
			await datasetCall(datasetsApi(scope, `tags/${encodeURIComponent(name)}`), {
				method: 'PUT',
				body: { path, version, move }
			});
			toast.success(
				move ? t('datasets.tagMoved', { tag: name, version }) : t('datasets.tagged', { version })
			);
			open = false;
			ontagged();
		} catch (e) {
			if (e instanceof DatasetError && e.status === 409 && typeof e.body.version === 'number')
				taken = e.body.version;
			else error = (e as Error).message;
		} finally {
			pending = false;
		}
	}
</script>

<AnchoredForm
	bind:open
	{anchor}
	title={t('datasets.tagVersion', { version })}
	submit={taken !== null ? t('datasets.moveTag') : t('datasets.addTag')}
	{pending}
	{error}
	onsubmit={() => submit(taken !== null)}
	onclosed={reset}
>
	<Input
		bind:value={name}
		oninput={() => (taken = null)}
		aria-label={t('common.name')}
		placeholder={t('datasets.example', { example: 'v1.0' })}
		autocomplete="off"
		spellcheck="false"
		aria-invalid={!!error}
	/>
	{#snippet note()}
		{#if taken !== null}
			<p class="text-foreground" role="status">
				{t('datasets.tagTaken', { tag: name, on: taken, version })}
			</p>
		{:else}
			<p>{t('datasets.tagHint')}</p>
		{/if}
	{/snippet}
</AnchoredForm>
