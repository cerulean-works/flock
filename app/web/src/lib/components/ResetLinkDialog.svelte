<script lang="ts">
	import { Button, CopyBlock, Dialog, FormError } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { dateTime } from '#lib/utils.ts';

	interface Props {
		open: boolean;
		user: { id: number; name: string; email: string };
		/** The page action creating the link (`?/reset`). */
		action: string;
	}

	let { open = $bindable(), user, action }: Props = $props();

	// Flock shows the link only once.
	let link = $state<{ url: string; expires_at: number } | null>(null);
	const mutation = new Mutation<{ reset: { url: string; expires_at: number } }>({
		done: (data) => (link = data.reset)
	});
</script>

<Dialog.Root
	bind:open
	onOpenChangeComplete={(o) => {
		if (!o) {
			link = null;
			mutation.reset();
		}
	}}
>
	<Dialog.Content class="sm:max-w-md">
		<Dialog.Header>
			<Dialog.Title>{t('settings.resetTitle', { name: user.name })}</Dialog.Title>
			<Dialog.Description>
				{#if link}
					{t('settings.resetSend', { email: user.email, until: dateTime(link.expires_at) })}
				{:else}
					{t('settings.resetCreate', { email: user.email })}
				{/if}
			</Dialog.Description>
		</Dialog.Header>
		{#if link}
			<CopyBlock text={link.url} />
			<Dialog.Footer>
				<Dialog.Close variant="primary">{t('settings.done')}</Dialog.Close>
			</Dialog.Footer>
		{:else}
			<form method="POST" {action} class="grid gap-4" use:enhance={mutation.enhance}>
				<input type="hidden" name="user" value={user.id} />
				<FormError error={mutation.error} />
				<Dialog.Footer>
					<Dialog.Close>{t('common.cancel')}</Dialog.Close>
					<Button variant="primary" type="submit" pending={mutation.pending}
						>{t('settings.createResetLink')}</Button
					>
				</Dialog.Footer>
			</form>
		{/if}
	</Dialog.Content>
</Dialog.Root>
