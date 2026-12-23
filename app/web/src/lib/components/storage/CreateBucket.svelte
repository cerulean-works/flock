<script lang="ts">
	import { Button, Input } from '@cerulean-works/ui';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { bucketNameError } from '#lib/s3.ts';
	import AnchoredForm from '../AnchoredForm.svelte';

	/** `nameLimit`: the longest name this server allows. */
	let { nameLimit }: { nameLimit: number } = $props();

	let open = $state(false);
	let button = $state<HTMLElement | null>(null);
	let name = $state('');
	// Checked as it's typed; an empty field says nothing until it's sent.
	const invalid = $derived(name ? bucketNameError(name, nameLimit) : null);
	const creating = new Mutation<{ bucket: string }>({
		validate: () => bucketNameError(name, nameLimit),
		success: ({ bucket }) => t('storage.bucketCreated', { bucket }),
		done: () => (open = false)
	});
</script>

<!-- A button for the section header, opening a small form under it that names the new bucket. -->
<Button
	variant={open ? 'quiet-on' : 'quiet'}
	size="bar"
	bind:ref={button}
	onclick={() => (open = !open)}
	icon="plus"
>
	{t('storage.createBucket')}
</Button>
<AnchoredForm
	bind:open
	anchor={button}
	title={t('storage.createBucket')}
	submit={t('storage.createBucket')}
	action="?/createBucket"
	enhance={creating.enhance}
	pending={creating.pending}
	error={invalid ?? creating.error}
	disabled={!!invalid}
	onclosed={() => {
		name = '';
		creating.reset();
	}}
>
	<input type="hidden" name="limit" value={nameLimit} />
	<Input
		name="name"
		bind:value={name}
		aria-label={t('common.name')}
		placeholder={t('storage.bucketExample')}
		aria-invalid={!!(invalid ?? creating.error)}
		autocomplete="off"
		spellcheck="false"
		maxlength={nameLimit}
		class="font-mono text-large placeholder:font-sans sm:text-body"
	/>
	{#snippet note()}
		{t('storage.bucketNote', { limit: nameLimit })}
	{/snippet}
</AnchoredForm>
