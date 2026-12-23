<script lang="ts">
	import { Avatar, Button, DropdownMenu, Textarea, hint, toast } from '@cerulean-works/ui';
	import { page } from '$app/state';
	import { issueUrl, type CommentThread } from '#lib/comments.ts';
	import { getComments } from '#lib/comments.svelte.ts';
	import { t } from '#lib/i18n/index.ts';
	import { relativeTime } from '#lib/utils.ts';

	/** A thread and its reply field; without a thread, the one being written. */
	let {
		thread,
		where,
		onfold
	}: {
		thread?: CommentThread;
		where: string;
		/** In the list: folds the thread back to its line. */
		onfold?: () => void;
	} = $props();

	const comments = getComments()!;
	/** The comment about to be deleted, once its reader says so. */
	let deleting = $state<number | null>(null);
	let pending = $state(false);
	let refused = $state<string | null>(null);
	const now = Date.now() / 1000;

	async function run(change: Promise<string | null>) {
		pending = true;
		refused = await change;
		pending = false;
		return !refused;
	}
	async function send() {
		const body = comments.typed;
		if (!body.trim() || pending) return;
		const id = comments.open;
		if (!(await run(thread ? comments.reply(thread.id, body) : comments.create(body)))) return;
		// Unless another thread was opened meanwhile, and written in.
		if (comments.open === id) comments.typed = '';
	}
	function onkeydown(e: KeyboardEvent) {
		if (e.key !== 'Enter' || !(e.metaKey || e.ctrlKey)) return;
		e.preventDefault();
		void send();
	}
	function linkTo(id: number) {
		const url = new URL(page.url.href);
		url.searchParams.set('thread', String(id));
		return url.href;
	}
	async function copyLink(id: number) {
		await navigator.clipboard.writeText(linkTo(id));
		toast(t('comments.copied'));
	}
</script>

<div class="flex min-w-0 flex-col gap-3">
	<div class="flex h-7 items-center gap-0.5">
		<span class="min-w-0 flex-1 truncate text-small text-muted-foreground" {@attach hint(where)}
			>{where}</span
		>
		{#if thread}
			{@const id = thread.id}
			{#if thread.can_resolve}
				{@const label = t(thread.resolved ? 'comments.reopen' : 'comments.resolve')}
				<Button
					variant={thread.resolved ? 'quiet-on' : 'quiet'}
					size="icon-sm"
					icon="circle-check"
					aria-label={label}
					disabled={pending}
					{@attach hint(label)}
					onclick={() => run(comments.resolve(id, !thread.resolved))}
				/>
			{/if}
			<DropdownMenu.Root>
				<DropdownMenu.Trigger
					variant="quiet"
					size="icon-sm"
					icon="ellipsis"
					aria-label={t('comments.actions')}
				/>
				<DropdownMenu.Content align="end" class="w-52">
					<DropdownMenu.Item onSelect={() => copyLink(id)} icon="copy"
						>{t('comments.copyLink')}</DropdownMenu.Item
					>
					{#if comments.data.issue_repo}
						{@const url = issueUrl(comments.data.issue_repo, thread, where, linkTo(id))}
						<DropdownMenu.Item
							icon="external-link"
							onSelect={() => window.open(url, '_blank', 'noopener')}
							>{t('comments.openIssue')}</DropdownMenu.Item
						>
					{/if}
				</DropdownMenu.Content>
			</DropdownMenu.Root>
		{/if}
		{#if onfold}
			<Button
				variant="quiet"
				size="icon-sm"
				icon="chevron-up"
				aria-label={t('comments.fold')}
				{@attach hint(`${t('comments.fold')}  Esc`)}
				onclick={onfold}
			/>
		{/if}
	</div>
	{#if thread?.detached}
		<p class="-mt-3 text-small text-muted-foreground">{t('comments.detached')}</p>
	{/if}
	{#each thread?.comments ?? [] as c (c.id)}
		{@const name = c.author?.name ?? t('comments.deletedUser')}
		<article class="group/comment flex gap-2" aria-label={t('comments.by', { name })}>
			<Avatar {name} src={c.author?.avatar_url} decorative />
			<div class="min-w-0 flex-1">
				<p class="flex h-5 items-center gap-1.5">
					<span class="truncate font-medium">{name}</span>
					<span class="flex-none text-small text-muted-foreground"
						>{relativeTime(c.created_at, now)}</span
					>
					{#if c.can_delete}
						<Button
							variant="quiet"
							size="icon-xs"
							icon="trash"
							class="ml-auto opacity-0 group-hover/comment:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100"
							aria-label={t('comments.delete')}
							{@attach hint(t('comments.delete'))}
							disabled={pending}
							onclick={() => (deleting = c.id)}
						/>
					{/if}
				</p>
				<p class="wrap-anywhere whitespace-pre-wrap">{c.body}</p>
				{#if deleting === c.id}
					<div class="mt-1.5 flex items-center gap-1.5" role="alert">
						<span class="flex-1 text-small text-muted-foreground">{t('comments.deleteAsk')}</span>
						<Button variant="ghost" size="sm" onclick={() => (deleting = null)}
							>{t('common.cancel')}</Button
						>
						<Button
							variant="destructive"
							size="sm"
							{pending}
							onclick={() => run(comments.remove(thread!.id, c.id))}>{t('common.delete')}</Button
						>
					</div>
				{/if}
			</div>
		</article>
	{/each}
	{#if comments.data.can_write}
		<form
			class="flex flex-col gap-2"
			onsubmit={(e) => {
				e.preventDefault();
				void send();
			}}
		>
			<Textarea
				bind:value={comments.typed}
				class={thread ? 'min-h-8' : undefined}
				rows={1}
				readonly={pending}
				maxlength={10000}
				placeholder={t(thread ? 'comments.reply' : 'comments.add')}
				aria-label={t(thread ? 'comments.reply' : 'comments.add')}
				{onkeydown}
			/>
			{#if refused}<p class="text-small text-destructive" role="alert">{refused}</p>{/if}
			{#if !thread || comments.typed.trim()}
				<Button
					variant="primary"
					size="sm"
					type="submit"
					class="self-end"
					{pending}
					disabled={!comments.typed.trim()}>{t(thread ? 'comments.reply' : 'comments.send')}</Button
				>
			{/if}
		</form>
	{:else}
		<Button
			variant="outline"
			size="sm"
			href="/login?{new URLSearchParams({ next: page.url.pathname + page.url.search })}"
			>{t('comments.signIn')}</Button
		>
	{/if}
</div>
