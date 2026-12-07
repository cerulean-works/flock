<script lang="ts">
	import { DropdownMenu } from '@cerulean-works/ui';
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
	<DropdownMenu.Trigger
		variant="ghost"
		size="icon-xs"
		icon="ellipsis"
		class={className}
		aria-label="{group.name} actions"
	/>
	<DropdownMenu.Content align="end" class="w-44">
		<DropdownMenu.Item href={editGroupHref(entity, project, group.id)} icon="pencil">
			Edit group…
		</DropdownMenu.Item>
		<DropdownMenu.Separator />
		<DropdownMenu.Item variant="destructive" onSelect={() => (deleting = true)} icon="trash">
			Delete group…
		</DropdownMenu.Item>
	</DropdownMenu.Content>
</DropdownMenu.Root>

<DeleteGroupDialog bind:open={deleting} {entity} {project} {group} />
