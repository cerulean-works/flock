<script lang="ts">
	import { Button, Checkbox, Icon, Popover } from '@cerulean-works/ui';
	import type { SvelteSet } from 'svelte/reactivity';

	interface Props {
		/** Every column of the dataset. */
		names: string[];
		/** The columns the viewer hid; they aren't read. */
		hidden: SvelteSet<string>;
	}

	let { names, hidden }: Props = $props();

	const shown = $derived(names.filter((n) => !hidden.has(n)).length);
</script>

<Popover.Root>
	<Popover.Trigger>
		{#snippet child({ props })}
			<Button {...props} variant={hidden.size ? 'quiet-on' : 'quiet'} size="bar" icon="columns-3">
				<span class="max-sm:sr-only">Columns</span>
				{#if hidden.size}<span class="text-muted-foreground tabular-nums"
						>{shown}/{names.length}</span
					>{/if}
			</Button>
		{/snippet}
	</Popover.Trigger>
	<Popover.Content align="end" class="max-h-96 w-64 gap-1 overflow-y-auto">
		<div class="flex items-center justify-between pb-1">
			<p class="text-small text-muted-foreground">Columns shown</p>
			{#if hidden.size}
				<button class="text-small text-link hover:underline" onclick={() => hidden.clear()}>
					Show all
				</button>
			{/if}
		</div>
		{#each names as name (name)}
			<label class="flex items-center gap-2 py-1 text-body">
				<Checkbox
					checked={!hidden.has(name)}
					onCheckedChange={(on) => (on ? hidden.delete(name) : hidden.add(name))}
				/>
				<span class="truncate font-mono text-small">{name}</span>
			</label>
		{/each}
	</Popover.Content>
</Popover.Root>
