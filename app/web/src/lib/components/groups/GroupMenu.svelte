<script lang="ts">
	import { Button, DropdownMenu, Icon } from '@cerulean-works/ui';
	import { editGroupHref } from '#lib/groups.ts';
	import DeleteGroupDialog from './DeleteGroupDialog.svelte';

	/** A group's menu in the sidebar, as a project's: edit it, or delete it. */

	interface Props {
		entity: string;
		project: string;
		group: { id: number; name: string };
		class?: string;
	}

	let { entity, project, group, class: className }: Props = $props();

	let deleting = $state(false);
</script>

<DropdownMenu.Root>
	<DropdownMenu.Trigger>
		{#snippet child({ props })}
			<Button
				{...props}
				variant="ghost"
				size="icon-xs"
				class={className}
				aria-label="{group.name} actions"
				icon="ellipsis"
			/>
		{/snippet}
	</DropdownMenu.Trigger>
	<DropdownMenu.Content align="end" class="w-44">
		<DropdownMenu.Item>
			{#snippet child({ props })}
				<a {...props} href={editGroupHref(entity, project, group.id)}>
					<Icon name="pencil" /> Edit group…
				</a>
			{/snippet}
		</DropdownMenu.Item>
		<DropdownMenu.Separator />
		<DropdownMenu.Item variant="destructive" onSelect={() => (deleting = true)} icon="trash">
			Delete group…
		</DropdownMenu.Item>
	</DropdownMenu.Content>
</DropdownMenu.Root>

<DeleteGroupDialog bind:open={deleting} {entity} {project} {group} />
