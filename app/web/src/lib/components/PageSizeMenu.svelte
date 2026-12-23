<script lang="ts">
	import { DropdownMenu, Icon, hint } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';

	// The floating pager's "100 per page" control, after a divider: the runs table's and Home's.
	interface Props {
		size: number;
		sizes: readonly number[];
		/** What's counted, as "Runs per page". */
		label: string;
		onsize: (size: number) => void;
	}

	let { size, sizes, label, onsize }: Props = $props();

	let open = $state(false);

	function pick(value: string) {
		// Closed here: a navigation re-renders the menu, which would otherwise stay open.
		open = false;
		const n = Number(value);
		if (n !== size) onsize(n);
	}
</script>

<span class="mx-0.5 h-5 w-px bg-border" aria-hidden="true"></span>
<!-- A menu rather than a select: its items act on click, so the click doesn't land on the row
     under the menu once it closes. -->
<DropdownMenu.Root bind:open>
	<DropdownMenu.Trigger
		variant="ghost"
		size="sm"
		class="font-normal"
		aria-label={label}
		{@attach hint(label)}
	>
		{t('lists.perPage', { n: size })}
		<Icon name="chevron-down" size="sm" class="text-muted-foreground" />
	</DropdownMenu.Trigger>
	<DropdownMenu.Content side="top" align="end" class="w-40">
		<DropdownMenu.Group>
			<DropdownMenu.GroupHeading>{label}</DropdownMenu.GroupHeading>
			<DropdownMenu.RadioGroup value={String(size)} onValueChange={pick}>
				{#each sizes as n (n)}
					<DropdownMenu.RadioItem value={String(n)}>{n}</DropdownMenu.RadioItem>
				{/each}
			</DropdownMenu.RadioGroup>
		</DropdownMenu.Group>
	</DropdownMenu.Content>
</DropdownMenu.Root>
