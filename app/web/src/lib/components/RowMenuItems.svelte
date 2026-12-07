<script lang="ts">
	import { DropdownMenu, Icon } from '@cerulean-works/ui';

	/**
	 * A data list row's menu items (D133), for its ⋯ and a right-click alike: the row's own, or,
	 * when it is one of several checked, the selection's (as the runs table's menu does).
	 */
	interface Props {
		/** What the menu acts on when it's several rows: "3 datasets". */
		many?: string | null;
		/** A dataset's row also forks it (023); one row only. */
		onfork?: () => void;
		/** One row only. */
		onrename?: () => void;
		/** Datasets blend from their selection. */
		onblend?: () => void;
		/** A stored file downloads; one row only. */
		ondownload?: () => void;
		/** Lists whose rows move from their menu (models, D166) say so. */
		onmove?: () => void;
		/** Left out where nothing can be deleted (a read-only bucket). */
		ondelete?: () => void;
	}

	let { many = null, onfork, onrename, onblend, ondownload, onmove, ondelete }: Props = $props();
	const before = $derived(!!(many ? onblend : onfork || onrename || ondownload) || !!onmove);
</script>

{#if many}
	<!-- Plain text, not a group's heading: the items after it are not in a group. -->
	<div class="px-2 py-1.5 text-small text-muted-foreground">{many}</div>
	{#if onblend}
		<DropdownMenu.Item onSelect={onblend} icon="blend">Blend…</DropdownMenu.Item>
	{/if}
{:else}
	{#if ondownload}
		<DropdownMenu.Item onSelect={ondownload} icon="download">Download</DropdownMenu.Item>
	{/if}
	{#if onfork}
		<DropdownMenu.Item onSelect={onfork} icon="git-fork">Fork…</DropdownMenu.Item>
	{/if}
	{#if onrename}
		<DropdownMenu.Item onSelect={onrename} icon="pencil">Rename…</DropdownMenu.Item>
	{/if}
{/if}
{#if onmove}
	<DropdownMenu.Item onSelect={onmove} icon="folder-input">Move…</DropdownMenu.Item>
{/if}
{#if ondelete}
	{#if before}<DropdownMenu.Separator />{/if}
	<DropdownMenu.Item variant="destructive" onSelect={ondelete} icon="trash">
		{many ? `Delete ${many}…` : 'Delete…'}
	</DropdownMenu.Item>
{/if}
