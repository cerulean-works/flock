<script lang="ts">
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { commentsPage } from '#lib/comments.ts';
	import { Comments, setComments } from '#lib/comments.svelte.ts';
	import { pageKeymap } from '#lib/palette/context.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import CommentsPanel from '#lib/components/comments/CommentsPanel.svelte';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();

	const comments = new Comments(() => ({
		entity: page.params.entity!,
		project: page.params.project!,
		key: commentsPage(page.route.id, page.params)
	}));
	setComments(comments);

	// Read once the page is drawn and idle: comments never hold up what they are about.
	$effect(() => {
		void [page.params.entity, page.params.project, comments.page];
		comments.close();
		const idle = window.requestIdleCallback ?? ((f: () => void) => setTimeout(f, 200));
		const handle = idle(() => void comments.load());
		return () => (window.cancelIdleCallback ?? clearTimeout)(handle as number);
	});
	// A link to a thread opens it, and the list, which has it when no plot shows its place.
	onMount(() => {
		const id = Number(page.url.searchParams.get('thread'));
		if (id) [comments.open, comments.shown] = [id, true];
	});
	const keymap = pageKeymap();
	$effect(() =>
		comments.page
			? keymap.register({
					shortcuts: [
						{
							id: 'comments',
							label: t('comments.title'),
							keys: '⇧ C',
							run: () => comments.toggle()
						}
					]
				})
			: undefined
	);
</script>

<div class="relative flex min-h-0 flex-1">
	<div class="flex min-w-0 flex-1 flex-col">{@render children()}</div>
	{#if comments.shown && comments.page}<CommentsPanel />{/if}
</div>
