<script lang="ts">
	import { Button, DropdownMenu, Icon } from '@cerulean-works/ui';
	import { pinnedAt, setPinned } from '#lib/project-pins.svelte.ts';
	import type { ProjectInfo } from '#lib/types.ts';
	import DeleteProjectDialog from './DeleteProjectDialog.svelte';
	import ProjectDialog from './ProjectDialog.svelte';

	interface Props {
		entity: string;
		project: ProjectInfo;
		from?: 'project' | 'list';
		/** For the trigger, e.g. to show it only while its row is hovered. */
		class?: string;
	}

	let { entity, project, from = 'list', class: className }: Props = $props();

	let editing = $state(false);
	let deleting = $state(false);
	const pinned = $derived(pinnedAt(project) != null);
</script>

<DropdownMenu.Root>
	<DropdownMenu.Trigger>
		{#snippet child({ props })}
			<Button
				{...props}
				variant="ghost"
				size="icon-xs"
				class={className}
				aria-label="{project.name} actions"
				icon="ellipsis"
			/>
		{/snippet}
	</DropdownMenu.Trigger>
	<DropdownMenu.Content align="end" class="w-44">
		<DropdownMenu.Item onSelect={() => setPinned(entity, project.name, !pinned)}>
			{#if pinned}<Icon name="star-off" /> Unpin{:else}<Icon name="star" /> Pin{/if}
		</DropdownMenu.Item>
		<DropdownMenu.Item onSelect={() => (editing = true)} icon="pencil">
			Edit project…
		</DropdownMenu.Item>
		<DropdownMenu.Separator />
		<DropdownMenu.Item variant="destructive" onSelect={() => (deleting = true)} icon="trash">
			Delete project…
		</DropdownMenu.Item>
	</DropdownMenu.Content>
</DropdownMenu.Root>

<ProjectDialog bind:open={editing} {entity} {project} {from} />
<DeleteProjectDialog bind:open={deleting} {entity} {project} {from} />
