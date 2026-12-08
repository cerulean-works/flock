<script lang="ts">
	/**
	 * A named board on the org's Evals page (041): one short ranked table per column of its
	 * suite, the key column first, each with the board's best models in that column. The whole
	 * board is one click away.
	 */
	import { suiteLabel } from '#lib/eval-table.ts';
	import { formatScore } from '#lib/evals.ts';
	import { evalsHref, type Board } from '#lib/leaderboard.ts';

	let { org, board }: { org: string; board: Board } = $props();

	/** Rows a table shows: enough to read the top of a board, few enough to keep it a glance. */
	const TOP = 5;

	const named = $derived(board.board!);
	const tables = $derived(
		board.columns.map((column) => {
			const ranked = board.rows
				.filter((row) => row.cells[column.key]?.rank != null)
				.sort((a, b) => a.cells[column.key].rank! - b.cells[column.key].rank!);
			return { column, label: suiteLabel(column.key, column.scale), ranked };
		})
	);
</script>

<section class="grid gap-3">
	<h2 class="flex items-baseline gap-2 text-[15px] font-medium">
		<a class="hover:underline" href={evalsHref(org, named.name)}>{named.name}</a>
		<span class="text-small font-normal text-muted-foreground">
			{named.suite}, by {named.key} · {board.rows.length} model{board.rows.length === 1 ? '' : 's'}
		</span>
	</h2>
	<div class="grid grid-cols-[repeat(auto-fill,minmax(15rem,1fr))] gap-3">
		{#each tables as { column, label, ranked } (column.key)}
			<div class="grid content-start gap-1.5 bg-card px-3 py-2.5">
				<div class="flex items-baseline justify-between gap-2 text-small">
					<span class="truncate font-medium" title={column.key}>
						{label.group === label.name ? label.name : `${label.group} · ${label.name}`}
					</span>
					{#if column.key === named.key}
						<span class="flex-none text-micro text-muted-foreground">key metric</span>
					{/if}
				</div>
				{#if ranked.length}
					<ol class="grid gap-0.5 text-small tabular-nums">
						{#each ranked.slice(0, TOP) as row (`${row.project}/${row.run}/${row.step}`)}
							<li class="flex items-baseline gap-2">
								<span class="w-4 flex-none text-right text-muted-foreground">
									{row.cells[column.key].rank}
								</span>
								<span class="min-w-0 flex-1 truncate" title={row.name}>{row.model}</span>
								<span class="flex-none">
									{formatScore(
										row.cells[column.key].value,
										column.scale === 'accuracy' ? 'acc' : (column.scale ?? 'score')
									)}
								</span>
							</li>
						{/each}
					</ol>
					{#if ranked.length > TOP}
						<a
							class="text-micro text-muted-foreground hover:underline"
							href={evalsHref(org, named.name)}
						>
							All {ranked.length}
						</a>
					{/if}
				{:else}
					<p class="text-small text-muted-foreground">Not ranked</p>
				{/if}
			</div>
		{/each}
	</div>
</section>
