<script lang="ts">
	import { Avatar, Button, EmptyState, Segmented, hint } from '@cerulean-works/ui';
	import { panelOf, type CommentThread } from '#lib/comments.ts';
	import { getComments } from '#lib/comments.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { num } from '#lib/i18n/plural.ts';
	import { relativeTime } from '#lib/utils.ts';
	import Thread from './CommentThread.svelte';

	/** The page's threads, beside it: a click opens one at its pin, or here when it has none. */
	const comments = getComments()!;
	let list = $state<'open' | 'resolved'>('open');
	const threads = $derived(
		comments.data.threads
			.filter((th) => th.resolved === (list === 'resolved'))
			.toSorted((a, b) => b.comments.at(-1)!.created_at - a.comments.at(-1)!.created_at)
	);
	const now = Date.now() / 1000;

	const TABLES = {
		runs: 'comments.runsTable',
		'results/suites': 'comments.suitesTable',
		'results/tasks': 'comments.tasksTable'
	} as const;
	function whereOf({ anchor: { element, point }, run_name }: CommentThread) {
		const of = panelOf(element) ?? t(TABLES[element as keyof typeof TABLES]);
		if (point?.kind === 'row') return `${of} · ${point.row}`;
		const name = point ? (run_name ?? point.run) : null;
		const where = name ? `${of} · ${name}` : of;
		return point?.kind === 'step' ? `${where} · ${t('charts.atStep', { value: num(point.step) })}` : where;
	}
</script>

<aside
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
				{@const first = th.comments[0]}
				{@const name = first.author?.name ?? t('comments.deletedUser')}
				{@const here = comments.open === th.id && !comments.pinned.has(th.id)}
				<li class="border-b border-divider">
					{#if here}
						<div class="p-4"><Thread thread={th} where={whereOf(th)} /></div>
					{:else}
						<button
							type="button"
							class={[
								'flex w-full gap-2 px-4 py-3 text-left hover:bg-muted',
								comments.open === th.id && 'bg-muted'
							]}
							onclick={() => (comments.open = th.id)}
						>
							<Avatar {name} src={first.author?.avatar_url} decorative />
							<span class="min-w-0 flex-1">
								<span class="flex items-center gap-1.5">
									<span class="truncate font-medium">{name}</span>
									<span class="flex-none text-small text-muted-foreground"
										>{relativeTime(first.created_at, now)}</span
									>
									{#if th.comments.length > 1}
										<span class="ml-auto flex-none text-small text-muted-foreground"
											>{t('comments.replies', { n: th.comments.length - 1 })}</span
										>
									{/if}
								</span>
								<span class="line-clamp-2 wrap-anywhere">{first.body}</span>
								<span class="block truncate text-small text-muted-foreground">{whereOf(th)}</span>
								{#if th.detached}
									<span class="block text-small text-muted-foreground"
										>{t('comments.detached')}</span
									>
								{/if}
							</span>
						</button>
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
