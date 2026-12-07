<script lang="ts">
	import { Section } from '@cerulean-works/ui';
	import type { Snippet } from 'svelte';

	interface Props {
		/** Its anchor, and its entry in the settings sidebar. */
		id: string;
		title: string;
		/** How many things it lists (members, accounts), muted beside the heading. */
		count?: number;
		children: Snippet;
	}

	let { id, title, count, children }: Props = $props();
</script>

<!--
	One section of a settings page: the library's Section, in the anchor the settings sidebar's
	table of contents jumps to and follows (`data-toc`, which Section has no place for).
-->
<section {id} data-toc class="scroll-mt-6 not-first:mt-8">
	<Section {title} count={count?.toLocaleString('en-US')} id="{id}-heading">
		<div class="[&>:first-child]:mt-0">{@render children()}</div>
	</Section>
</section>
