<script lang="ts">
	import { Icon, Popover, cn } from '@cerulean-works/ui';
	import type { Snippet } from 'svelte';

	/**
	 * A picker's field: a select-like button showing the value, which opens its list in a popover.
	 * The whole field is the trigger, so it reads as changeable on sight.
	 */
	interface Props {
		open?: boolean;
		/** The field's content: the value now. */
		children: Snippet;
		/** The popover's content: a `PickerList`, with anything it browses around it. */
		list: Snippet;
		id?: string;
		disabled?: boolean;
		'aria-label'?: string;
		/** The field's size, over the default full-width one. */
		class?: string;
		onOpenChange?: (open: boolean) => void;
	}

	let {
		open = $bindable(false),
		children,
		list,
		id,
		disabled = false,
		'aria-label': ariaLabel,
		class: className,
		onOpenChange
	}: Props = $props();

	let content = $state<HTMLElement | null>(null);
</script>

<Popover.Root bind:open {onOpenChange}>
	<Popover.Trigger
		{disabled}
		{id}
		aria-label={ariaLabel}
		class={cn(
			'group/field w-full min-w-0 justify-start gap-2 border-input bg-transparent text-left font-normal',
			'hover:bg-muted/60 data-[state=open]:border-ring',
			className
		)}
	>
		{@render children()}
		<Icon
			name="chevron-down"
			size="sm"
			class="flex-none text-muted-foreground group-hover/field:text-foreground"
		/>
	</Popover.Trigger>
	<!-- Opening focuses the search box, even when a button (the dataset picker's folder trail)
	     comes before it: typing filters at once. -->
	<Popover.Content
		bind:ref={content}
		align="start"
		class="w-(--bits-popover-anchor-width) max-w-[calc(100vw-2rem)] min-w-80 gap-0 p-0"
		onOpenAutoFocus={(e) => {
			e.preventDefault();
			content?.querySelector<HTMLElement>('[role=combobox]')?.focus();
		}}
	>
		{@render list()}
	</Popover.Content>
</Popover.Root>
