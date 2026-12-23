<script lang="ts">
	import type { CommentPoint } from '#lib/comments.ts';
	import { getComments } from '#lib/comments.svelte.ts';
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

	const comments = getComments();
	const pins = $derived.by(() => {
		if (!comments) return [];
		const draft = comments.draft?.element === element ? comments.draft.point : null;
		return [
			...comments.on(element).map((th) => ({ thread: th, point: th.anchor.point })),
			{ thread: undefined, point: draft }
		].flatMap(({ thread, point }) => {
			const at = point && place(point);
			return at ? [{ id: thread?.id ?? ('draft' as const), thread, point, at }] : [];
		});
	});
</script>

<!-- A range's pin is at its right end, so the thread opens beside the range, not over it. -->
{#each pins as { id, thread, point, at } (id)}
	{#if at.width != null}
		<div
			class={[
				'pointer-events-none absolute inset-y-0 border-x border-ring/40',
				comments?.open === id ? 'bg-ring/15' : 'bg-ring/5'
			]}
			style:left="{at.left}%"
			style:width="{at.width}%"
		></div>
	{/if}
	<div
		class={[
			'pointer-events-none absolute z-1',
			at.width == null ? '-translate-y-full' : '-translate-x-full'
		]}
		style:left="{at.left + (at.width ?? 0)}%"
		style:top="{at.top}%"
	>
		<CommentPin {thread} where={where(point)} />
	</div>
{/each}
