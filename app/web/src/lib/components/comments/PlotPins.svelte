<script lang="ts">
	import { Popover } from '@cerulean-works/ui';
	import { clusters, type CommentPoint, type CommentThread } from '#lib/comments.ts';
	import { getComments } from '#lib/comments.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import CommentItem from './CommentItem.svelte';
	import CommentPin from './CommentPin.svelte';

	/** Where a point is drawn on its plot, in percent; a range has a width. */
	interface Place {
		left: number;
		top: number;
		width?: number;
	}

	/** The pins on a plot: on its lines, and over the ranges commented on. */
	let {
		element,
		place,
		where
	}: {
		element: string;
		/** Null for a point the plot doesn't show now. */
		place: (point: CommentPoint) => Place | null;
		where: (point: CommentPoint) => string;
	} = $props();

	/** A pin's size, in pixels: closer ones are drawn as one, and one needs this much above it. */
	const PIN = 24;
	const comments = getComments();
	let width = $state(0);
	let height = $state(0);
	const pins = $derived.by(() => {
		if (!comments) return [];
		const draft = comments.draft?.element === element ? comments.draft.point : null;
		return [
			...comments.on(element).map((th) => ({ thread: th, point: th.anchor.point })),
			{ thread: undefined, point: draft }
		].flatMap(({ thread, point }) => {
			const at = point && place(point);
			if (!at) return [];
			const x = ((at.left + (at.width ?? 0)) / 100) * width;
			return [{ thread, point, at, x, y: (at.top / 100) * height }];
		});
	});
	// The open one stands alone, so its thread has a pin to open from.
	const isOpen = (thread?: CommentThread) => (thread?.id ?? 'draft') === comments?.open;
	const groups = $derived([
		...clusters(
			pins.filter((p) => !isOpen(p.thread)),
			PIN
		),
		...pins.filter((p) => isOpen(p.thread)).map((p) => [p])
	]);
</script>

<div
	class="pointer-events-none absolute inset-0"
	bind:clientWidth={width}
	bind:clientHeight={height}
>
	{#each pins as { thread, at } (thread?.id ?? 'draft')}
		{#if at.width != null}
			<div
				class={[
					'absolute inset-y-0 border-x border-ring/40',
					isOpen(thread) ? 'bg-ring/15' : 'bg-ring/5'
				]}
				style:left="{at.left}%"
				style:width="{at.width}%"
			></div>
		{/if}
	{/each}
	<!-- A range's pin is at its right end, so the thread opens beside the range, not over it. -->
	{#each groups as group (group[0].thread?.id ?? 'draft')}
		{@const { thread, point, at, x, y } = group[0]}
		{@const below = y < PIN}
		<div
			class={[
				'absolute z-1',
				!below && '-translate-y-full',
				at.width != null && '-translate-x-full'
			]}
			style:left="{x}px"
			style:top="{y}px"
		>
			{#if group.length === 1}
				<CommentPin {thread} where={where(point)} {below} />
			{:else}
				<Popover.Root>
					<Popover.Trigger>
						{#snippet child({ props })}
							<button
								{...props}
								type="button"
								data-comment-group
								class={[
									'pointer-events-auto grid h-6 min-w-6 place-items-center rounded-full bg-popover px-1.5 text-small font-medium tabular-nums ring-1 ring-foreground/30 outline-none focus-visible:ring-2 focus-visible:ring-ring',
									below ? 'rounded-tl-none' : 'rounded-bl-none'
								]}
								aria-label={t('comments.here', { n: group.length })}
								onpointerdown={(e) => e.stopPropagation()}>{group.length}</button
							>
						{/snippet}
					</Popover.Trigger>
					<Popover.Content
						align="start"
						collisionPadding={16}
						class="max-h-80 w-80 gap-0 overflow-y-auto p-0"
					>
						{#each group as { thread } (thread!.id)}<CommentItem thread={thread!} />{/each}
					</Popover.Content>
				</Popover.Root>
			{/if}
		</div>
	{/each}
</div>
