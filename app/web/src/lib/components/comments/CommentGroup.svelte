<script lang="ts">
	import { Popover } from '@cerulean-works/ui';
	import type { CommentThread } from '#lib/comments.ts';
	import { t } from '#lib/i18n/index.ts';
	import CommentItem from './CommentItem.svelte';

	/** One pin for threads whose own would cover each other: their number, and a list to pick from. */
	let {
		threads,
		below = false,
		class: className
	}: { threads: CommentThread[]; below?: boolean; class?: string } = $props();

	let open = $state(false);
</script>

<Popover.Root bind:open>
	<Popover.Trigger>
		{#snippet child({ props })}
			<button
				{...props}
				type="button"
				data-comment-group
				class={[
					'pointer-events-auto grid h-6 min-w-6 flex-none place-items-center rounded-full bg-popover px-1.5 text-small font-medium tabular-nums ring-1 ring-foreground/30 outline-none focus-visible:ring-2 focus-visible:ring-ring',
					below ? 'rounded-tl-none' : 'rounded-bl-none',
					className
				]}
				aria-label={t('comments.here', { n: threads.length })}
				onpointerdown={(e) => e.stopPropagation()}>{threads.length}</button
			>
		{/snippet}
	</Popover.Trigger>
	<!-- A pick opens the thread at a pin of its own. -->
	<Popover.Content
		align="start"
		collisionPadding={16}
		class="max-h-80 w-80 gap-0 overflow-y-auto p-0"
		onclick={() => (open = false)}
		onCloseAutoFocus={(e) => e.preventDefault()}
	>
		{#each threads as thread (thread.id)}<CommentItem {thread} />{/each}
	</Popover.Content>
</Popover.Root>
