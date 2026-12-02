<script lang="ts">
	import { hint } from '#lib/hint.svelte.ts';
	import SlidersHorizontalIcon from '@lucide/svelte/icons/sliders-horizontal';
	import { toast } from 'svelte-sonner';
	import { invalidateAll } from '$app/navigation';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Checkbox } from '#lib/components/ui/checkbox/index.js';
	import * as Popover from '#lib/components/ui/popover/index.js';
	import MenuSearch from '#lib/components/MenuSearch.svelte';
	import { suiteLabel } from '#lib/eval-table.ts';
	import type { Board } from '#lib/leaderboard.ts';

	/**
	 * The leaderboard's columns (E9, E28): one list the whole org shares, ticked here and saved as
	 * it changes. A tick adds a column at the end; none ticked shows the top suites again.
	 */
	interface Props {
		org: string;
		board: Board;
	}

	let { org, board }: Props = $props();

	let open = $state(false);
	let query = $state('');
	let saving = $state(false);

	// Every column one could show: each scored suite, then each task's metric a row holds.
	const choices = $derived.by(() => {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- built here, never kept
		const tasks = new Set<string>();
		for (const row of [...board.rows, ...board.other_settings])
			for (const key of Object.keys(row.values))
				if (!key.startsWith('suites/') && !key.endsWith('/docs_per_second')) tasks.add(key);
		return [...Object.keys(board.suites).sort(), ...[...tasks].sort()];
	});
	const shown = $derived(board.headline ?? board.columns.map((c) => c.key));
	const listed = $derived.by(() => {
		const q = query.trim().toLowerCase();
		const all = [...shown, ...choices.filter((c) => !shown.includes(c))];
		return all.filter((c) => !q || c.toLowerCase().includes(q));
	});

	async function save(next: string[] | null) {
		saving = true;
		try {
			const res = await fetch(`/api/orgs/${encodeURIComponent(org)}/leaderboard/suites`, {
				method: 'PUT',
				headers: { 'content-type': 'application/json' },
				body: JSON.stringify({ suites: next })
			});
			if (!res.ok) throw new Error(`Flock responded ${res.status}`);
			await invalidateAll();
		} catch (e) {
			toast.error(`Couldn’t change the columns: ${(e as Error).message}`);
		} finally {
			saving = false;
		}
	}

	const toggle = (key: string) =>
		save(shown.includes(key) ? shown.filter((k) => k !== key) : [...shown, key]);
</script>

<Popover.Root bind:open onOpenChange={(o) => o && (query = '')}>
	<Popover.Trigger>
		{#snippet child({ props })}
			<Button
				{...props}
				variant={board.headline ? 'quiet-on' : 'quiet'}
				size="icon-bar"
				aria-label="Columns"
				{@attach hint('Columns')}
			>
				<SlidersHorizontalIcon />
			</Button>
		{/snippet}
	</Popover.Trigger>
	<Popover.Content
		align="end"
		collisionPadding={16}
		class="flex w-80 flex-col gap-0 p-0"
		onOpenAutoFocus={(e) => e.preventDefault()}
	>
		<MenuSearch placeholder="Search columns…" label="Search columns" bind:value={query} />
		<div class="max-h-80 overflow-y-auto p-1 text-[13px]" aria-busy={saving}>
			{#each listed as key (key)}
				{@const scale = board.suites[key]?.scale ?? null}
				<label
					class="flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 hover:bg-accent"
					{@attach hint(key)}
				>
					<Checkbox
						checked={shown.includes(key)}
						disabled={saving}
						onCheckedChange={() => void toggle(key)}
					/>
					<span class="min-w-0 flex-1 truncate">
						{suiteLabel(key, scale).group}
						{#if suiteLabel(key, scale).name !== suiteLabel(key, scale).group}
							<span class="text-muted-foreground">· {suiteLabel(key, scale).name}</span>
						{/if}
						{#if key.includes('/')}
							<span class="text-faint">{key.split('/')[1]}</span>
						{/if}
					</span>
				</label>
			{:else}
				<p class="px-2 py-2 text-xs text-muted-foreground">No columns match.</p>
			{/each}
		</div>
		<!-- Everyone in the org reads the same board. -->
		<div class="flex items-center gap-2 border-t border-divider px-3 py-2">
			<span class="min-w-0 flex-1 truncate text-xs text-muted-foreground"
				>Shared with everyone in {org}</span
			>
			{#if board.headline}
				<Button variant="quiet" size="bar" disabled={saving} onclick={() => void save(null)}
					>Reset</Button
				>
			{/if}
		</div>
	</Popover.Content>
</Popover.Root>
