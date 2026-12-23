<script lang="ts">
	import { clusters, type CommentPoint, type CommentThread } from '#lib/comments.ts';
	import { getComments } from '#lib/comments.svelte.ts';
	import CommentGroup from './CommentGroup.svelte';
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
				<CommentGroup threads={group.map((p) => p.thread!)} {below} />
			{/if}
		</div>
	{/each}
</div>
