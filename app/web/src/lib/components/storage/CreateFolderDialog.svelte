<script lang="ts">
	import { Input } from '@cerulean-works/ui';
	import Message from '#lib/components/Message.svelte';
	import { t } from '#lib/i18n/index.ts';
	import { bucketCall, folderNameError, s3Uri } from '#lib/storage.ts';
	import AnchoredForm from '../AnchoredForm.svelte';

	interface Props {
		open: boolean;
		/** The button it opens from. */
		anchor?: HTMLElement | null;
		org: string;
		bucket: string;
		/** The folder it goes in (ending in `/`, or empty). */
		prefix: string;
		/** Once it's made, with its key. */
		oncreated: (prefix: string) => void;
	}

	let { open = $bindable(), anchor = null, org, bucket, prefix, oncreated }: Props = $props();

	let name = $state('');
	let pending = $state(false);
	let error = $state<string | null>(null);

	async function create() {
		error = folderNameError(name);
		if (error) return;
		pending = true;
		const key = `${prefix}${name.trim()}/`;
		try {
			await bucketCall(org, bucket, 'folders', { prefix: key });
			open = false;
			oncreated(key);
		} catch (err) {
			error = (err as Error).message;
		} finally {
			pending = false;
		}
	}
</script>

<AnchoredForm
	bind:open
	{anchor}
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
	{#snippet note()}
		<Message text={t('storage.folderNote', { uri: s3Uri(bucket, prefix) })}>
			{#snippet uri(inner)}<span class="font-mono">{inner}</span>{/snippet}
		</Message>
	{/snippet}
</AnchoredForm>
