<script lang="ts">
	import { tick, untrack } from 'svelte';
	import { Button, EmptyState, Segmented, hint } from '@cerulean-works/ui';
	import { whereOf } from '#lib/comments.ts';
	import { getComments } from '#lib/comments.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import CommentItem from './CommentItem.svelte';
	import Thread from './CommentThread.svelte';

	/** The page's threads, beside it: a click opens one at its pin, or here when it has none. */
	const comments = getComments()!;
	let list = $state<'open' | 'resolved'>('open');
	const threads = $derived(
		comments.data.threads
			.filter((th) => th.resolved === (list === 'resolved'))
			.toSorted((a, b) => b.comments.at(-1)!.created_at - a.comments.at(-1)!.created_at)
	);
	// A thread opened by a link may be resolved: with no pin, the list has to show it.
	const opened = $derived(comments.thread?.id);
	$effect(() => {
		if (opened == null) return;
		untrack(() => {
			if (!comments.pinned.has(opened)) list = comments.thread?.resolved ? 'resolved' : 'open';
		});
	});
	let aside = $state<HTMLElement>();
	const items = () => [...aside!.querySelectorAll<HTMLElement>('[data-comment-item]')];

	/** Folds the open thread, and leaves the cursor on its line. */
	async function fold() {
		const id = comments.open;
		comments.close();
		await tick();
		items()
			.find((el) => el.dataset.commentItem === String(id))
			?.focus();
	}

	const STEP: Record<string, number> = { ArrowDown: 1, j: 1, ArrowUp: -1, k: -1 };
	/** The list's own keys: the page behind has a cursor on the same ones. */
	function onkeydown(e: KeyboardEvent) {
		if (e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented) return;
		if (e.key === 'Escape' && comments.open != null) {
			e.stopPropagation();
			void fold();
			return;
		}
		const all = items();
		const at = all.indexOf(e.target as HTMLElement);
		if (at < 0) return;
		if (e.key === 'Enter') e.stopPropagation();
		if (!(e.key in STEP)) return;
		e.preventDefault();
		e.stopPropagation();
		all[at + STEP[e.key]]?.focus();
	}
</script>

<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<aside
	bind:this={aside}
	{onkeydown}
	class="flex w-80 flex-none flex-col border-l border-divider bg-background max-md:absolute max-md:inset-x-0 max-md:bottom-0 max-md:z-30 max-md:h-1/2 max-md:w-auto max-md:border-t max-md:border-l-0"
	aria-label={t('comments.title')}
>
	<header class="flex h-11 flex-none items-center gap-2 pr-2 pl-4">
		<h2 class="flex-1 font-medium">{t('comments.title')}</h2>
		<Segmented
			bind:value={list}
			size="sm"
			label={t('comments.title')}
			options={[
				{ value: 'open', label: t('comments.open') },
				{ value: 'resolved', label: t('comments.resolved') }
			]}
		/>
		<Button
			variant="quiet"
			size="icon-bar"
			icon="x"
			aria-label={t('comments.close')}
			{@attach hint(t('comments.close'))}
			onclick={() => comments.toggle()}
		/>
	</header>
	{#if threads.length}
		<ul class="min-h-0 flex-1 overflow-y-auto">
			{#each threads as th (th.id)}
				{@const where = whereOf(th.anchor.element, th.anchor.point, th.run_name)}
				{@const here = comments.open === th.id && !comments.pinned.has(th.id)}
				<li class="border-b border-divider">
					{#if here}
						<div class="p-4"><Thread thread={th} {where} onfold={fold} /></div>
					{:else}
						<CommentItem thread={th} />
					{/if}
				</li>
			{/each}
		</ul>
	{:else}
		<EmptyState
			title={t(list === 'open' ? 'comments.none' : 'comments.noneResolved')}
			description={list === 'open' ? t('comments.noneHelp') : undefined}
		/>
	{/if}
</aside>
