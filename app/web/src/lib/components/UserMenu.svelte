<script lang="ts">
	import { ConfirmDialog, DropdownMenu, toast } from '@cerulean-works/ui';
	import ShieldOffIcon from '@lucide/svelte/icons/shield-off';
	import { enhance } from '$app/forms';
	import { Mutation } from '#lib/data/mutation.svelte.ts';
	import { postAction } from '#lib/data/post-action.ts';
	import type { UserInfo } from '#lib/types.ts';
	import ResetLinkDialog from './ResetLinkDialog.svelte';

	/** A super admin's actions on an account; `self` is the signed-in user's own. */
	let { user, self }: { user: UserInfo; self: boolean } = $props();

	const promoting = new Mutation({
		toastErrors: true,
		success: () =>
			user.is_superadmin
				? `${user.name} is now a super admin`
				: `${user.name} is no longer a super admin`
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
		aria-label="{user.name} actions"
		disabled={promoting.pending}
	/>
	<DropdownMenu.Content align="end" class="w-56">
		{#if !user.is_superadmin}
			<DropdownMenu.Item onSelect={() => promote?.requestSubmit()} icon="shield">
				Make super admin
			</DropdownMenu.Item>
		{:else if self}
			<DropdownMenu.Item onSelect={() => (demotingSelf = true)}>
				<ShieldOffIcon
					size={16}
					strokeWidth={1.75}
					class="mr-1.5 inline align-[-3px] text-muted-foreground"
				/> Stop being a super admin…
			</DropdownMenu.Item>
		{:else}
			<DropdownMenu.Item onSelect={() => promote?.requestSubmit()}>
				<ShieldOffIcon
					size={16}
					strokeWidth={1.75}
					class="mr-1.5 inline align-[-3px] text-muted-foreground"
				/> Remove super admin
			</DropdownMenu.Item>
		{/if}
		{#if !self}
			<DropdownMenu.Item onSelect={() => (resetting = true)} icon="key-round">
				Password reset link…
			</DropdownMenu.Item>
			<DropdownMenu.Separator />
			<DropdownMenu.Item variant="destructive" onSelect={() => (deleting = true)} icon="trash">
				Delete account…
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
		title="Stop being a super admin?"
		description="You keep your organization roles but lose this page. Only another super admin can undo this."
		confirmLabel="Stop being a super admin"
		danger
		onconfirm={async () => {
			await postAction('?/superadmin', { user: user.id, value: 'false' });
			toast.success('You’re no longer a super admin');
		}}
	/>
{:else}
	<ResetLinkDialog bind:open={resetting} {user} action="?/reset" />
	<ConfirmDialog
		bind:open={deleting}
		title="Delete {user.name}’s account?"
		description="They can’t sign in and their wandb keys stop working. Their runs stay. There is no undo."
		confirmLabel="Delete account"
		danger
		onconfirm={async () => {
			await postAction('?/deleteUser', { user: user.id });
			toast.success(`Deleted ${user.name}’s account`);
		}}
	/>
{/if}
