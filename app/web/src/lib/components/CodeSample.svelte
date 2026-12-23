<script lang="ts" module>
	import hljs from 'highlight.js/lib/core';
	import bash from 'highlight.js/lib/languages/bash';
	import python from 'highlight.js/lib/languages/python';

	// Only what the app's samples are written in. Registering again is harmless, so this sits
	// beside Markdown's own set.
	if (!hljs.getLanguage('python')) hljs.registerLanguage('python', python);
	if (!hljs.getLanguage('bash')) hljs.registerLanguage('bash', bash);

	export type CodeLanguage = 'python' | 'bash';
</script>

<script lang="ts">
	import { CopyButton } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { ClassValue } from 'svelte/elements';

	interface Props {
		code: string;
		/** The language the code is highlighted as. */
		lang: CodeLanguage;
		/** The copy button's name. */
		label?: string;
		/** Wraps long lines instead of scrolling them: a one-line command, read whole. */
		wrap?: boolean;
		class?: ClassValue;
	}

	let { code, lang, label = t('lists.copyCode'), wrap = false, class: className }: Props = $props();

	const html = $derived(hljs.highlight(code, { language: lang }).value);
</script>

<!--
	The library's CopyBlock with the code highlighted, which the library's doesn't do: a sample
	in Python or bash. Text that isn't code (a URL, a key) goes in CopyBlock itself.
-->
<!-- min-w-0: in a grid, a long line scrolls rather than widening the column. -->
<div
	class={[
		'code-sample flex min-w-0 items-start gap-1 rounded-md bg-muted py-1 pr-1 pl-3',
		className
	]}
>
	<!-- Focusable, so a line longer than the block scrolls from the keyboard. -->
	<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
	<!-- eslint-disable svelte/no-at-html-tags -- highlight.js escapes the code it marks up -->
	<pre
		class={[
			'min-w-0 flex-1 py-0.5 font-mono text-small leading-5 [tab-size:4]',
			wrap ? 'break-words whitespace-pre-wrap' : 'overflow-x-auto'
		]}
		tabindex={wrap ? undefined : 0}><code class="hljs language-{lang}">{@html html}</code></pre>
	<!-- eslint-enable svelte/no-at-html-tags -->
	<CopyButton text={code} {label} size="icon-xs" class="hover:bg-background/60" />
</div>

<!-- Token colours are the --hl-* tokens in layout.css, which Markdown's code uses too. -->
<style>
	.code-sample :global(:is(.hljs-comment, .hljs-quote)) {
		color: var(--hl-comment);
		font-style: italic;
	}
	.code-sample :global(:is(.hljs-keyword, .hljs-literal, .hljs-doctag)) {
		color: var(--hl-keyword);
	}
	.code-sample :global(:is(.hljs-string, .hljs-regexp, .hljs-symbol)) {
		color: var(--hl-string);
	}
	.code-sample :global(:is(.hljs-number, .hljs-bullet)) {
		color: var(--hl-number);
	}
	.code-sample :global(:is(.hljs-title, .hljs-section)) {
		color: var(--hl-title);
	}
	.code-sample :global(:is(.hljs-type, .hljs-built_in, .hljs-title.class_)) {
		color: var(--hl-type);
	}
	.code-sample :global(:is(.hljs-attr, .hljs-attribute, .hljs-variable, .hljs-property)) {
		color: var(--hl-attr);
	}
	.code-sample :global(.language-bash .hljs-built_in) {
		color: var(--hl-title);
	}
	.code-sample :global(:is(.hljs-operator, .hljs-punctuation)) {
		color: var(--muted-foreground);
	}
	.code-sample :global(.hljs-meta) {
		color: var(--hl-meta);
	}
	.code-sample :global(.hljs-params) {
		color: inherit;
	}
</style>
