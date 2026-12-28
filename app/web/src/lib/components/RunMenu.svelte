<script lang="ts">
	import { DropdownMenu } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { getWorkspace } from '#lib/workspace/workspace.svelte.ts';
	import RunMenuItems from './RunMenuItems.svelte';

	let { row }: { row: number } = $props();

	const ws = getWorkspace();
</script>

<!-- Shown on row hover; stays visible while its menu is open. In a selection of several, it acts
     on the selection (two eval runs compare from here). -->
<DropdownMenu.Root>
	<DropdownMenu.Trigger
		variant="quiet"
		size="icon-sm"
		class="run-menu -mr-1.5 size-6 flex-none opacity-0 group-hover/row:opacity-100 focus-visible:opacity-100 data-[state=open]:opacity-100 pointer-coarse:opacity-100"
		aria-label={t('common.actionsFor', { name: ws.nameOf(row) })}
		icon="ellipsis"
	/>
	<DropdownMenu.Content align="start" class="w-48">
		<RunMenuItems {row} />
	</DropdownMenu.Content>
</DropdownMenu.Root>
