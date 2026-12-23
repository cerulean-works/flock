<script lang="ts">
	import { Avatar, Button, FormError } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import OrgMark from '#lib/components/shell/OrgMark.svelte';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { AVATAR_TYPES, avatarFileError } from '#lib/utils.ts';

	interface Props {
		/** A person's (round) or an organization's (square) picture. */
		kind: 'user' | 'org';
		name: string;
		src: string | null;
	}

	let { kind, name, src }: Props = $props();

	let input = $state<HTMLInputElement>();
	let form = $state<HTMLFormElement>();

	const uploading = new Mutation({
		validate: (data) => avatarFileError(data.get('avatar')),
		success: () => t('settings.pictureUpdated'),
		done: () => form?.reset()
	});
	const removing = new Mutation({ success: () => t('settings.pictureRemoved'), toastErrors: true });

	const busy = $derived(uploading.pending || removing.pending);
	// A failed upload is reset too, so picking the same file again tries again.
	$effect(() => {
		if (uploading.error) form?.reset();
	});
</script>

<div class="flex items-center gap-4">
	{#if kind === 'user'}
		<Avatar {name} {src} size="md" decorative class="size-16 text-title" />
	{:else}
		<OrgMark {name} {src} class="size-16 text-display" />
	{/if}
	<div class="grid min-w-0 gap-2">
		<div class="flex flex-wrap gap-2">
			<!-- Picking a file sends it: there is nothing else to fill in. -->
			<form
				method="POST"
				action="?/avatar"
				enctype="multipart/form-data"
				bind:this={form}
				use:enhance={uploading.enhance}
			>
				<input
					bind:this={input}
					type="file"
					name="avatar"
					accept={AVATAR_TYPES.join(',')}
					class="sr-only"
					tabindex="-1"
					aria-hidden="true"
					onchange={() => input?.files?.length && form?.requestSubmit()}
				/>
				<Button
					variant="outline"
					disabled={busy}
					onclick={() => input?.click()}
					pending={uploading.pending}
				>
					{src ? t('settings.changePicture') : t('settings.uploadPicture')}
				</Button>
			</form>
			{#if src}
				<form method="POST" action="?/removeAvatar" use:enhance={removing.enhance}>
					<Button type="submit" variant="ghost" disabled={busy}>{t('common.remove')}</Button>
				</form>
			{/if}
		</div>
		<p class="text-body text-muted-foreground">{t('settings.pictureRules')}</p>
		<FormError error={uploading.error} />
	</div>
</div>
