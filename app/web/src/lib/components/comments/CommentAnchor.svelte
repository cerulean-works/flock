<script lang="ts">
	import { Button, hint } from '@cerulean-works/ui';
	import type { CommentPoint } from '#lib/comments.ts';
	import { getComments } from '#lib/comments.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import CommentPin from './CommentPin.svelte';

	/**
	 * Makes the element it sits in commentable: its threads' pins and, while comments are open, the
	 * button that starts one. `element` is an id that stays (see `CommentAnchor` in
	 * #lib/comments.ts), `row` or `run` the table row it sits in, `where` what readers call it.
	 */
	let { element, where, row, run }: { element: string; where: string; row?: string; run?: string } =
		$props();

	const comments = getComments();
	const point = $derived<CommentPoint | null>(
		run != null ? { kind: 'run', run } : row != null ? { kind: 'row', row } : null
	);
</script>

{#if comments?.page}
	{#each comments.at(element, point) as thread (thread.id)}
		<CommentPin {thread} {where} class="relative z-1" />
	{/each}
	{#if comments.draftAt(element, point)}
		<CommentPin {where} class="relative z-1" />
	{:else if comments.active}
		<Button
			variant="ghost"
			size="icon-xs"
			icon="message-square"
			class="relative z-1 flex-none text-muted-foreground opacity-0 group-hover/card:opacity-100 group-hover/row:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100"
			aria-label={t('comments.add')}
			{@attach hint(t('comments.add'))}
			onpointerdown={(e: PointerEvent) => e.stopPropagation()}
			onclick={() => comments.compose(element, point)}
		/>
	{/if}
{/if}
