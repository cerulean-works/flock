<script lang="ts">
	import { ConfirmDialog, DropdownMenu, toast } from '@cerulean-works/ui';
	import { enhance } from '$app/forms';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { postAction } from '#lib/data/post-action.ts';
	import { t } from '#lib/i18n/index.ts';
	import type { Member } from '#lib/types.ts';
	import ResetLinkDialog from './ResetLinkDialog.svelte';

	interface Props {
		org: string;
		member: Member;
		/** The member is the signed-in user. */
		self: boolean;
		/** The signed-in user administers the org. */
		admin: boolean;
	}

	let { org, member, self, admin }: Props = $props();

	const role = $derived(member.role === 'admin' ? 'member' : 'admin');
	// The role asked for: by the time the toast shows, the reloaded member already has it.
	let asked = 'member';
	const changing = new Mutation({
		toastErrors: true,
		submit: (form) => (asked = String(form.get('role'))),
		success: () => {
			const admin = asked === 'admin';
			return self
				? t('settings.youAreNow', { org, admin })
				: t('settings.memberIsNow', { name: member.name, admin });
		}
	});
	let roleForm = $state<HTMLFormElement>();

	let resetting = $state(false);
	let removing = $state(false);
</script>

<!-- Members can only leave; admins change roles, reset passwords and remove members. -->
{#if admin || self}
	<DropdownMenu.Root>
		<DropdownMenu.Trigger
			variant="ghost"
			size="icon-sm"
			icon="ellipsis"
			aria-label={t('settings.actionsOf', { name: member.name })}
			disabled={changing.pending}
		/>
		<DropdownMenu.Content align="end" class="w-56">
			{#if admin}
				<DropdownMenu.Item onSelect={() => roleForm?.requestSubmit()} icon="user-cog">
					{#if self}
						{role === 'admin' ? t('settings.makeMeAdmin') : t('settings.stepDown')}
					{:else}
						{role === 'admin' ? t('settings.makeAdmin') : t('settings.makeMember')}
					{/if}
				</DropdownMenu.Item>
				{#if !self}
					<DropdownMenu.Item onSelect={() => (resetting = true)} icon="key-round">
						{t('settings.passwordResetMore')}
					</DropdownMenu.Item>
				{/if}
				<DropdownMenu.Separator />
			{/if}
			{#if self}
				<DropdownMenu.Item variant="destructive" onSelect={() => (removing = true)} icon="log-out">
					{t('settings.leaveMore', { org })}
				</DropdownMenu.Item>
			{:else}
				<DropdownMenu.Item
					variant="destructive"
					onSelect={() => (removing = true)}
					icon="user-minus"
				>
					{t('settings.removeFromMore', { org })}
				</DropdownMenu.Item>
			{/if}
		</DropdownMenu.Content>
	</DropdownMenu.Root>

	<form method="POST" action="?/role" bind:this={roleForm} use:enhance={changing.enhance} hidden>
		<input type="hidden" name="user" value={member.id} />
		<input type="hidden" name="role" value={role} />
	</form>
	<ResetLinkDialog bind:open={resetting} user={member} action="?/reset" />
	<ConfirmDialog
		bind:open={removing}
		title={self
			? t('settings.leaveTitle', { org })
			: t('settings.removeTitle', { name: member.name, org })}
		description={self ? t('settings.leaveNote') : t('settings.removeNote')}
		confirmLabel={self ? t('settings.leave') : t('common.remove')}
		danger
		onconfirm={async () => {
			await postAction('?/remove', { user: member.id });
			toast.success(
				self ? t('settings.youLeft', { org }) : t('settings.memberRemoved', { name: member.name })
			);
		}}
	/>
{/if}
