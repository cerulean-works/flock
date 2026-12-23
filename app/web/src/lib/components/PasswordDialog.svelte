<script lang="ts">
	import { Button, Dialog, FormError, Input, Label } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { PROVIDER_NAMES, type Provider, type UserInfo } from '#lib/types.ts';

	interface Props {
		open: boolean;
		profile: Pick<UserInfo, 'email' | 'has_password' | Provider>;
	}

	let { open = $bindable(), profile }: Props = $props();

	// Whether there was a password as the form was sent: the reloaded profile always has one.
	let had = false;
	const saving = new Mutation({
		submit: () => (had = profile.has_password),
		success: () => (had ? t('settings.passwordChanged') : t('settings.passwordSet')),
		done: () => (open = false)
	});
</script>

<!-- Flock ends the user's other sessions when the password changes; this one continues. Closing
     the dialog drops what was typed. -->
<Dialog.Root bind:open onOpenChangeComplete={(o) => o || saving.reset()}>
	<Dialog.Content class="sm:max-w-md">
		<Dialog.Header>
			<Dialog.Title
				>{profile.has_password
					? t('settings.changePassword')
					: t('settings.setPassword')}</Dialog.Title
			>
			<Dialog.Description>
				{#if profile.has_password}
					{t('settings.changeSignsOut')}
				{:else if profile.google || profile.github}
					{t('settings.setPasswordProvider', {
						provider: PROVIDER_NAMES[profile.google ? 'google' : 'github']
					})}
				{:else}
					{t('settings.setPasswordEmail')}
				{/if}
			</Dialog.Description>
		</Dialog.Header>
		<form method="POST" action="?/password" class="grid gap-4" use:enhance={saving.enhance}>
			<!-- For password managers: the account the password belongs to. -->
			<input
				type="email"
				name="email"
				value={profile.email}
				autocomplete="username"
				hidden
				readonly
			/>
			{#if profile.has_password}
				<div class="grid gap-2">
					<Label for="current-password">{t('settings.currentPassword')}</Label>
					<Input
						id="current-password"
						name="current"
						type="password"
						autocomplete="current-password"
						required
					/>
				</div>
			{/if}
			<div class="grid gap-2">
				<Label for="new-password">{t('settings.newPassword')}</Label>
				<Input
					id="new-password"
					name="new"
					type="password"
					autocomplete="new-password"
					minlength={8}
					required
				/>
				<p class="text-small text-muted-foreground">{t('settings.passwordRule')}</p>
			</div>
			<div class="grid gap-2">
				<Label for="confirm-password">{t('settings.confirmPassword')}</Label>
				<Input
					id="confirm-password"
					name="confirm"
					type="password"
					autocomplete="new-password"
					required
				/>
			</div>
			<FormError error={saving.error} />
			<Dialog.Footer>
				<Dialog.Close>{t('common.cancel')}</Dialog.Close>
				<Button variant="primary" type="submit" pending={saving.pending}>
					{profile.has_password ? t('settings.changePassword') : t('settings.setPassword')}
				</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
