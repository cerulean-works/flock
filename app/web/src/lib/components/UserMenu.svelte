<script lang="ts">
	import { ConfirmDialog, DropdownMenu, toast } from '@cerulean-works/ui';
	import ShieldOffIcon from '@lucide/svelte/icons/shield-off';
	import { enhance } from '$app/forms';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { postAction } from '#lib/data/post-action.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { UserInfo } from '#lib/types.ts';
	import ResetLinkDialog from './ResetLinkDialog.svelte';

	/** A super admin's actions on an account; `self` is the signed-in user's own. */
	let { user, self }: { user: UserInfo; self: boolean } = $props();

	const promoting = new Mutation({
		toastErrors: true,
		success: () =>
			user.is_superadmin
				? t('settings.nowSuperAdmin', { name: user.name })
				: t('settings.noLongerSuperAdmin', { name: user.name })
	});
	let promote = $state<HTMLFormElement>();
	let demotingSelf = $state(false);
	let resetting = $state(false);
	let deleting = $state(false);
</script>

<DropdownMenu.Root>
	<DropdownMenu.Trigger
		variant="ghost"
		size="icon-sm"
		icon="ellipsis"
		aria-label={t('settings.actionsOf', { name: user.name })}
		disabled={promoting.pending}
	/>
	<DropdownMenu.Content align="end" class="w-56">
		{#if !user.is_superadmin}
			<DropdownMenu.Item onSelect={() => promote?.requestSubmit()} icon="shield">
				{t('settings.makeSuperAdmin')}
			</DropdownMenu.Item>
		{:else if self}
			<DropdownMenu.Item onSelect={() => (demotingSelf = true)}>
				<ShieldOffIcon
					size={16}
					strokeWidth={1.75}
					class="mr-1.5 inline align-[-3px] text-muted-foreground"
				/>
				{t('settings.stopSuperAdminMore')}
			</DropdownMenu.Item>
		{:else}
			<DropdownMenu.Item onSelect={() => promote?.requestSubmit()}>
				<ShieldOffIcon
					size={16}
					strokeWidth={1.75}
					class="mr-1.5 inline align-[-3px] text-muted-foreground"
				/>
				{t('settings.removeSuperAdmin')}
			</DropdownMenu.Item>
		{/if}
		{#if !self}
			<DropdownMenu.Item onSelect={() => (resetting = true)} icon="key-round">
				{t('settings.passwordResetMore')}
			</DropdownMenu.Item>
			<DropdownMenu.Separator />
			<DropdownMenu.Item variant="destructive" onSelect={() => (deleting = true)} icon="trash">
				{t('settings.deleteAccountMore')}
			</DropdownMenu.Item>
		{/if}
	</DropdownMenu.Content>
</DropdownMenu.Root>

<form
	method="POST"
	action="?/superadmin"
	bind:this={promote}
	use:enhance={promoting.enhance}
	hidden
>
	<input type="hidden" name="user" value={user.id} />
	<input type="hidden" name="value" value={String(!user.is_superadmin)} />
</form>
{#if self}
	<ConfirmDialog
		bind:open={demotingSelf}
		title={t('settings.stopSuperAdminTitle')}
		description={t('settings.stopSuperAdminNote')}
		confirmLabel={t('settings.stopSuperAdmin')}
		danger
		onconfirm={async () => {
			await postAction('?/superadmin', { user: user.id, value: 'false' });
			toast.success(t('settings.stoppedSuperAdmin'));
		}}
	/>
{:else}
	<ResetLinkDialog bind:open={resetting} {user} action="?/reset" />
	<ConfirmDialog
		bind:open={deleting}
		title={t('settings.deleteAccountTitle', { name: user.name })}
		description={t('settings.deleteAccountNote')}
		confirmLabel={t('settings.deleteAccount')}
		danger
		onconfirm={async () => {
			await postAction('?/deleteUser', { user: user.id });
			toast.success(t('settings.accountDeleted', { name: user.name }));
		}}
	/>
{/if}
