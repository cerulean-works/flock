<script lang="ts">
	import { Button, Picker, Popover } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import type { SvelteSet } from 'svelte/reactivity';

	interface Props {
		/** Every column of the dataset. */
		names: string[];
		/** The columns the viewer hid; they aren't read. */
		hidden: SvelteSet<string>;
	}

	let { names, hidden }: Props = $props();

	const shown = $derived(names.filter((n) => !hidden.has(n)));

	function show(next: string[]) {
		const on = new Set(next);
		for (const name of names) {
			if (on.has(name)) hidden.delete(name);
			else hidden.add(name);
		}
	}
</script>

<Popover.Root>
	<Popover.Trigger variant={hidden.size ? 'quiet-on' : 'quiet'} size="bar" icon="columns-3">
		<span class="max-sm:sr-only">{t('common.columns')}</span>
		{#if hidden.size}
			<span class="text-muted-foreground tabular-nums">{shown.length}/{names.length}</span>
		{/if}
	</Popover.Trigger>
	<Popover.Content align="end" class="w-64 gap-0 p-0">
		<Picker
			bind:value={() => shown, show}
			items={names.map((name) => ({ value: name, label: name }))}
			label={t('common.columns')}
			inline
			class="rounded-none border-0"
		/>
		{#if hidden.size}
			<div class="border-t border-divider p-1">
				<Button variant="quiet" size="sm" onclick={() => hidden.clear()}
					>{t('datasets.showAll')}</Button
				>
			</div>
		{/if}
	</Popover.Content>
</Popover.Root>
