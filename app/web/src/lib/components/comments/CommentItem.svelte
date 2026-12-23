<script lang="ts">
	import { Avatar } from '@cerulean-works/ui';
	import { whereOf, type CommentThread } from '#lib/comments.ts';
	import { getComments } from '#lib/comments.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { relativeTime } from '#lib/utils.ts';

	/** A thread as one item of a list; a click opens it. */
	let { thread }: { thread: CommentThread } = $props();

	const comments = getComments()!;
	const first = $derived(thread.comments[0]);
	const name = $derived(first.author?.name ?? t('comments.deletedUser'));
	const where = $derived(whereOf(thread.anchor.element, thread.anchor.point, thread.run_name));
	const now = Date.now() / 1000;
</script>

<button
	type="button"
	data-comment-item={thread.id}
	class={[
		'flex w-full gap-2 px-4 py-3 text-left outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset',
		comments.open === thread.id && 'bg-muted'
	]}
	onclick={() => comments.show(thread.id)}
>
	<Avatar {name} src={first.author?.avatar_url} decorative />
	<span class="min-w-0 flex-1">
		<span class="flex items-center gap-1.5">
			<span class="truncate font-medium">{name}</span>
			<span class="flex-none text-small text-muted-foreground"
				>{relativeTime(first.created_at, now)}</span
			>
			{#if thread.comments.length > 1}
				<span class="ml-auto flex-none text-small text-muted-foreground"
					>{t('comments.replies', { n: thread.comments.length - 1 })}</span
				>
			{/if}
		</span>
		<span class="line-clamp-2 wrap-anywhere">{first.body}</span>
		<span class="block truncate text-small text-muted-foreground">{where}</span>
		{#if thread.detached}
			<span class="block text-small text-muted-foreground">{t('comments.detached')}</span>
		{/if}
	</span>
</button>
