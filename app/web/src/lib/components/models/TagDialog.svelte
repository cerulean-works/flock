<script lang="ts">
	import { Input, toast } from '@cerulean-works/ui';
	import Message from '#lib/components/Message.svelte';
	import { t } from '#lib/i18n/index.ts';
	import type { Scope } from '#lib/scope.ts';
	import {
		ModelError,
		isCheckpoint,
		modelApi,
		modelCall,
		modelRef,
		tagError
	} from '#lib/models.ts';
	import AnchoredForm from '../AnchoredForm.svelte';

	interface Props {
		open: boolean;
		/** The ⋯ menu it opens from. */
		anchor?: HTMLElement | null;
		scope: Scope;
		name: string;
		/** The version to tag. */
		version: number;
		/** Called once the tag is on the version. */
		ontagged: () => void;
	}

	let { open = $bindable(), anchor = null, scope, name, version, ontagged }: Props = $props();

	// Reset once the form has closed, so its text stays put while it animates closed.
	let tag = $state('');
	let error = $state<string | null>(null);
	let pending = $state(false);
	/** The version the tag is already on, when it can move: the form then offers to. */
	let taken = $state<number | null>(null);
	/** The version a checkpoint tag is already on. It never moves (D107). */
	let fixed = $state<number | null>(null);

	function reset() {
		tag = '';
		error = null;
		taken = fixed = null;
	}

	async function submit(move: boolean) {
		const invalid = tagError(tag);
		if (invalid) {
			error = invalid;
			return;
		}
		error = null;
		pending = true;
		try {
			await modelCall(modelApi(scope, name, `tags/${encodeURIComponent(tag)}`), {
				method: 'PUT',
				body: { version, move }
			});
			toast.success(
				move ? t('models.tagMoved', { tag, version }) : t('models.tagged', { version })
			);
			open = false;
			ontagged();
		} catch (e) {
			if (e instanceof ModelError && e.status === 409 && typeof e.body.version === 'number') {
				if (isCheckpoint(tag)) fixed = e.body.version;
				else taken = e.body.version;
			} else error = (e as Error).message;
		} finally {
			pending = false;
		}
	}
</script>

<AnchoredForm
	bind:open
	{anchor}
	title={t('models.tagTitle', { version })}
	submit={taken !== null ? t('models.moveTag') : t('models.addTag')}
	{pending}
	{error}
	onsubmit={() => submit(taken !== null)}
	onclosed={reset}
>
	<Input
		bind:value={tag}
		oninput={() => {
			taken = fixed = null;
			error = null;
		}}
		aria-label={t('common.name')}
		placeholder={t('models.tagExample')}
		autocomplete="off"
		spellcheck="false"
		aria-invalid={!!error}
	/>
	{#snippet note()}
		{#if taken !== null}
			<p class="text-foreground" role="status">
				{t('models.tagTaken', { tag, taken, version })}
			</p>
		{:else if fixed !== null}
			<p class="text-destructive" role="alert">
				{t('models.tagFixed', { tag, version: fixed })}
			</p>
		{:else}
			<p>
				<Message text={t('models.tagNote', { ref: `${modelRef(scope, name)}@${tag || 'tag'}` })}>
					{#snippet ref(inner)}<span class="font-mono">{inner}</span>{/snippet}
				</Message>
			</p>
		{/if}
	{/snippet}
</AnchoredForm>
