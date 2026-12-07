<script lang="ts">
	import { Button, Icon, hint } from '@cerulean-works/ui';
	import type { ClassValue } from 'svelte/elements';

	interface Props {
		/** What goes on the clipboard. */
		text: string;
		/** The button's name, e.g. "Copy ID". */
		label?: string;
		class?: ClassValue;
		/** Once the text is on the clipboard. */
		oncopied?: () => void;
	}

	let { text, label = 'Copy', class: className, oncopied }: Props = $props();

	let copied = $state(false);
	let timer: ReturnType<typeof setTimeout> | undefined;

	async function copy() {
		await navigator.clipboard.writeText(text);
		copied = true;
		clearTimeout(timer);
		timer = setTimeout(() => (copied = false), 1500);
		oncopied?.();
	}
</script>

<Button
	variant="ghost"
	size="icon-sm"
	class={[copied ? 'text-state-finished' : 'text-muted-foreground', className]}
	aria-label={copied ? 'Copied' : label}
	{@attach hint(copied ? 'Copied' : label)}
	onclick={copy}
>
	{#if copied}<Icon name="check" />{:else}<Icon name="copy" />{/if}
</Button>
