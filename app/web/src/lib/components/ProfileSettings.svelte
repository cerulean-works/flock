<script lang="ts">
	import { AutoSave, Button, FormError, Input, Label, SavedTick } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { SETTINGS_SUBHEADING } from '#lib/settings.ts';
	import type { UserInfo } from '#lib/types.ts';
	import { formText } from '#lib/utils.ts';
	import AvatarField from './AvatarField.svelte';
	import PasswordDialog from './PasswordDialog.svelte';

	let { profile }: { profile: UserInfo } = $props();

	// The name saves on Enter or when the field is left (G4); the picture as soon as it's picked.
	const nameSave = new AutoSave();
	const naming = new Mutation({
		validate: (form) => (formText(form, 'name') ? null : t('settings.enterYourName')),
		done: nameSave.saved
	});
	let name = $derived(profile.name);
	const renamed = $derived(name.trim() !== profile.name);
	let form = $state<HTMLFormElement>();
	let changingPassword = $state(false);
</script>

<!-- The account's Profile section: the picture, the name, the email and the password. -->
<section>
	<div>
		<AvatarField kind="user" name={profile.name} src={profile.avatar_url} />
	</div>
	<form
		method="POST"
		action="?/profile"
		class="mt-8 grid gap-2"
		bind:this={form}
		use:enhance={(input) => (renamed ? naming.enhance(input) : input.cancel())}
	>
		<Label for="profile-name">{t('common.name')}</Label>
		<div class="relative">
			<Input
				id="profile-name"
				name="name"
				bind:value={name}
				autocomplete="name"
				maxlength={128}
				class="pr-20"
				aria-invalid={!!naming.error}
				onblur={() => nameSave.save(form, renamed)}
				onkeydown={(e) => {
					// Escape puts back what's saved, as Linear does; leaving then sends nothing.
					if (e.key === 'Escape') {
						name = profile.name;
						e.currentTarget.blur();
					}
				}}
			/>
			<SavedTick saving={nameSave} pending={naming.pending} overlay />
		</div>
		<FormError error={naming.error} />
	</form>
	<div class="mt-8 grid gap-2">
		<Label for="profile-email">{t('settings.email')}</Label>
		<Input id="profile-email" value={profile.email} readonly />
	</div>
</section>

<section class="mt-12">
	<h3 class={SETTINGS_SUBHEADING}>{t('settings.password')}</h3>
	<div class="mt-4">
		<Button variant="outline" onclick={() => (changingPassword = true)}>
			{profile.has_password ? t('settings.changePassword') : t('settings.setPassword')}
		</Button>
	</div>
</section>

<PasswordDialog bind:open={changingPassword} {profile} />
