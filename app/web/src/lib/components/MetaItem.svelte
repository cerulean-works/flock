<script lang="ts">
	import { Icon, cn, hint, type IconName } from '@cerulean-works/ui';
	import type { Snippet } from 'svelte';

	interface Props {
		/** An icon drawn small before the text. */
		icon?: IconName;
		/** In the icon's place: a mark the library's icon set lacks. */
		lead?: Snippet;
		/** Makes the item a link. */
		href?: string;
		/** Hover text. */
		title?: string;
		/** Monospace, for IDs and other machine names. */
		mono?: boolean;
		/** A quiet chip, for a role or a status rather than a fact. */
		chip?: boolean;
		class?: string;
		children: Snippet;
	}

	let { icon, lead, href, title, mono, chip, class: className, children }: Props = $props();
</script>

<!-- One fact in a MetaRow. -->
<svelte:element
	this={href ? 'a' : 'span'}
	{href}
	{@attach hint(title)}
	class={cn(
		'inline-flex max-w-full min-w-0 items-center gap-1.5 tabular-nums',
		mono && 'font-mono text-small text-foreground/80',
		chip && 'h-5 rounded-full bg-muted px-2 text-small font-medium text-foreground',
		href && 'hover:text-link',
		className
	)}
>
	{#if lead}
		<span class="flex flex-none text-faint">{@render lead()}</span>
	{:else if icon}
		<Icon name={icon} size="sm" class="flex-none text-faint" />
	{/if}
	<span class="truncate">{@render children()}</span>
</svelte:element>
