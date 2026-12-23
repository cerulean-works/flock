<script lang="ts" module>
	/** A row menu's ⋯ trigger: shown on row hover, focus or while open; always on touch. */
	export const ROW_MENU_TRIGGER =
		'size-6 opacity-0 group-focus-within/row:opacity-100 group-hover/row:opacity-100 focus-visible:opacity-100 data-[state=open]:opacity-100 pointer-coarse:opacity-100';
</script>

<script lang="ts">
	import { DropdownMenu } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { Snippet } from 'svelte';

	interface Props {
		/** The row's name, for the button's label. */
		name: string;
		/** The menu's items (`RowMenuItems`). */
		children: Snippet;
	}

	let { name, children }: Props = $props();
</script>

<!-- A list row's ⋯ menu (D133): shown on row hover, always on touch screens, and while open. -->
<DropdownMenu.Root>
	<DropdownMenu.Trigger
		variant="quiet"
		size="icon-sm"
		icon="ellipsis"
		class={ROW_MENU_TRIGGER}
		aria-label={t('common.actionsFor', { name })}
	/>
	<DropdownMenu.Content align="end" class="w-48">
		{@render children()}
	</DropdownMenu.Content>
</DropdownMenu.Root>
