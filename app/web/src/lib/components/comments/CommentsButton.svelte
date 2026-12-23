<script lang="ts">
	import { Button, hint } from '@cerulean-works/ui';
	import { getComments } from '#lib/comments.svelte.ts';
	import { t } from '#lib/i18n/index.ts';

	/** Opens the page's comments, with how many are open; nothing on a page that has none. */
	const comments = getComments();
	const n = $derived(comments?.openThreads.length ?? 0);
</script>

{#if comments?.page}
	<Button
		variant={comments.shown ? 'quiet-on' : 'quiet'}
		size={n ? 'bar' : 'icon-bar'}
		icon="message-square"
		aria-label={t('comments.toggle')}
		aria-pressed={comments.shown}
		{@attach hint(t('comments.toggleHint'))}
		onclick={() => comments.toggle()}
	>
		{#if n}<span class="tabular-nums">{n}</span>{/if}
	</Button>
{/if}
