<script lang="ts">
	import { Button, hint } from '@cerulean-works/ui';
	interface Props {
		/** Run color; omitted for the "all runs" toggle. */
		color?: string;
		shown: boolean;
		/** Some but not all runs shown (header toggle). */
		partial?: boolean;
		label: string;
		onclick: () => void;
	}

	let { color, shown, partial = false, label, onclick }: Props = $props();
</script>

<!-- A run's color doubles as its visibility toggle: filled when plotted, a ring when hidden. -->
<Button
	variant="ghost"
	size="icon-xs"
	class="-mx-1 size-[22px] flex-none rounded-full"
	style="--run: {color ?? 'var(--foreground)'}"
	{onclick}
	aria-label={label}
	{@attach hint(label)}
	aria-pressed={shown}
>
	<span
		class={[
			'size-3 rounded-full border-2 border-(--run) transition-colors',
			shown && 'bg-(--run)',
			partial && 'bg-[linear-gradient(90deg,var(--run)_50%,transparent_50%)]'
		]}
	></span>
</Button>
