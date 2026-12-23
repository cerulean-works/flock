<script lang="ts">
	import { Avatar, Icon, Popover } from '@cerulean-works/ui';
	import { innerWidth } from 'svelte/reactivity/window';
	import type { CommentThread } from '#lib/comments.ts';
	import { getComments } from '#lib/comments.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import Thread from './CommentThread.svelte';

	/** A thread's mark, which opens it; without a thread, the one being written. */
	let {
		thread,
		where,
		below = false,
		class: className
	}: {
		thread?: CommentThread;
		where: string;
		/** The pin hangs under its point, its tip up. */
		below?: boolean;
		class?: string;
	} = $props();

	const comments = getComments()!;
	const id = $derived(thread?.id ?? 'draft');
	const first = $derived(thread?.comments[0]?.author);
	const name = $derived(first?.name ?? t('comments.deletedUser'));

	/** Beside the pin a thread has no room on a phone. */
	const side = $derived((innerWidth.current ?? 1024) < 768 ? 'bottom' : 'right');

	let mark = $state<HTMLElement | null>(null);
	$effect(() => {
		if (!thread) return;
		const { id } = thread;
		comments.pinned.add(id);
		return () => comments.pinned.delete(id);
	});
	// Opened from the list or a link: bring the pin into view, and its thread with it.
	$effect(() => {
		if (comments.open === id) mark?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
	});
</script>

<Popover.Root
	bind:open={() => comments.open === id, (open) => (open ? comments.show(id) : comments.close())}
>
	<Popover.Trigger>
		{#snippet child({ props })}
			<!-- A drop with its tip at the point, as Figma draws it. -->
			<button
				{...props}
				bind:this={mark}
				type="button"
				data-comment-pin
				class={[
					'pointer-events-auto grid size-6 flex-none place-items-center rounded-full bg-popover outline-none focus-visible:ring-2 focus-visible:ring-ring',
					below ? 'rounded-tl-none' : 'rounded-bl-none',
					comments.open === id ? 'ring-2 ring-ring' : 'ring-1 ring-foreground/30',
					className
				]}
				aria-label={thread ? t('comments.by', { name }) : t('comments.add')}
				onpointerdown={(e) => e.stopPropagation()}
			>
				{#if thread}
					<Avatar {name} src={first?.avatar_url} decorative />
				{:else}
					<Icon name="plus" size="sm" />
				{/if}
			</button>
		{/snippet}
	</Popover.Trigger>
	<Popover.Content align="start" {side} sideOffset={8} collisionPadding={16} class="w-80 p-3">
		<Thread {thread} {where} />
	</Popover.Content>
</Popover.Root>
