<script lang="ts" module>
	import type { Snippet } from 'svelte';

	export interface MessageProps {
		/** The message, already in the reader's language: `Run <code>flock login</code> first.` */
		text: string;
		/** How each tag in it is drawn, by the tag's name. Other angle brackets are text. */
		[tag: string]: string | Snippet<[string]>;
	}
</script>

<script lang="ts">
	let { text, ...tags }: MessageProps = $props();

	/** The text in order: plain parts, and tagged ones with the snippet that draws them. */
	const parts = $derived.by(() => {
		const names = Object.keys(tags).join('|');
		const found: { inner: string; draw?: Snippet<[string]> }[] = [];
		let end = 0;
		for (const match of text.matchAll(new RegExp(`<(${names})>(.*?)</\\1>`, 'gs'))) {
			found.push({ inner: text.slice(end, match.index) });
			found.push({ inner: match[2], draw: tags[match[1]] as Snippet<[string]> });
			end = match.index + match[0].length;
		}
		return [...found, { inner: text.slice(end) }];
	});
</script>

<!-- A sentence with links, code or emphasis inside it, kept whole so each language orders its own. -->
{#each parts as { inner, draw }, i (i)}{#if draw}{@render draw(inner)}{:else}{inner}{/if}{/each}
