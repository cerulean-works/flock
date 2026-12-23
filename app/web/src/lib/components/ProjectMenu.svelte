<script lang="ts">
	import { DropdownMenu } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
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
	<DropdownMenu.Trigger
		variant="ghost"
		size="icon-xs"
		icon="ellipsis"
		class={className}
		aria-label={t('shell.projectActions', { name: project.name })}
	/>
	<DropdownMenu.Content align="end" class="w-44">
		<DropdownMenu.Item
			onSelect={() => setPinned(entity, project.name, !pinned)}
			icon={pinned ? 'star-off' : 'star'}
		>
			{pinned ? t('shell.unpin') : t('shell.pin')}
		</DropdownMenu.Item>
		<DropdownMenu.Item onSelect={() => (editing = true)} icon="pencil">
			{t('shell.editProjectMore')}
		</DropdownMenu.Item>
		<DropdownMenu.Separator />
		<DropdownMenu.Item variant="destructive" onSelect={() => (deleting = true)} icon="trash">
			{t('shell.deleteProjectMore')}
		</DropdownMenu.Item>
	</DropdownMenu.Content>
</DropdownMenu.Root>

<ProjectDialog bind:open={editing} {entity} {project} {from} />
<DeleteProjectDialog bind:open={deleting} {entity} {project} {from} />
