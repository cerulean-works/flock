<script lang="ts">
	import { Icon } from '@cerulean-works/ui';
	import type { Crumb } from '#lib/storage.ts';

	interface Props {
		crumbs: Crumb[];
	}

	let { crumbs }: Props = $props();

	const LINK = 'rounded-sm underline-offset-3 hover:text-link hover:underline';
</script>

<!--
	Where a page is: every step a link, the last one the page itself. The same trail on every
	page, whether above a title or as a workspace header's subtitle.
-->
<nav aria-label="Breadcrumbs" class="min-w-0">
	<ol class="flex min-w-0 items-center gap-1 text-body text-muted-foreground">
		{#each crumbs as crumb, i (i)}
			{@const last = i === crumbs.length - 1}
			{#if i}<li aria-hidden="true" class="flex-none">
					<Icon name="chevron-right" size="sm" />
				</li>{/if}
			<li class={['min-w-0', last ? 'truncate' : 'flex-none']}>
				<a
					href={crumb.href}
					class={[LINK, last && 'text-foreground']}
					aria-current={last ? 'page' : undefined}
				>
					{crumb.label}
				</a>
			</li>
		{/each}
	</ol>
</nav>
