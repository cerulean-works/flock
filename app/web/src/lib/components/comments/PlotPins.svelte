<script lang="ts">
	import type { CommentPoint } from '#lib/comments.ts';
	import { getComments } from '#lib/comments.svelte.ts';
	import CommentPin from './CommentPin.svelte';

	export type StepPoint = Extract<CommentPoint, { kind: 'step' }>;

	/** The pins on a plot's lines. `place` says where a point is drawn (percent), if it is. */
	let {
		element,
		place,
		where
	}: {
		element: string;
		place: (point: StepPoint) => { left: number; top: number } | null;
		where: (point: StepPoint) => string;
	} = $props();

	const comments = getComments();
	const pins = $derived.by(() => {
		if (!comments) return [];
		const draft = comments.draft?.element === element ? comments.draft.point : null;
		return [
			...comments.on(element).map((th) => ({ thread: th, point: th.anchor.point })),
			{ thread: undefined, point: draft }
		].flatMap(({ thread, point }) => {
			if (point?.kind !== 'step') return [];
			const at = place(point);
			return at ? [{ thread, point, at }] : [];
		});
	});
</script>

{#each pins as { thread, point, at } (thread?.id ?? 'draft')}
	<div
		class="pointer-events-none absolute z-1 -translate-y-full"
		style:left="{at.left}%"
		style:top="{at.top}%"
	>
		<CommentPin {thread} where={where(point)} />
	</div>
{/each}
