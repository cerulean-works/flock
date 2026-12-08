<script lang="ts">
	/**
	 * A board at a glance (041): one short heat table per domain, each a model column and one
	 * column per language, so a reader skims a domain across languages. The domains are the five
	 * the team reports on, in one order on every board; one a suite doesn't score yet stays, empty.
	 * A suite with no `<suite>:<language>:<domain>` parts (a tier of bits per byte) is one table of
	 * its columns.
	 */
	import { suiteLabel } from '#lib/eval-table.ts';
	import { formatScore } from '#lib/evals.ts';
	import { modelName, type Board, type NamedBoard } from '#lib/leaderboard.ts';

	let { board, named }: { board: Board; named: NamedBoard } = $props();

	const DOMAINS = ['commonsense', 'reading', 'knowledge', 'mathematics', 'code'];

	const columns = $derived({
		...board.suites,
		...Object.fromEntries(board.columns.map((c) => [c.key, c]))
	});
	/** The languages the suite splits into: the middle part of each of its domain suites. */
	const languages = $derived([
		...new Set(
			Object.keys(columns).flatMap((key) => {
				const [suite, language, domain, ...rest] = key.split(':');
				return suite === named.suite && DOMAINS.includes(domain) && !rest.length ? [language] : [];
			})
		)
	]);
	const tables = $derived(
		languages.length
			? [
					{ title: 'Overall', keys: languages.map((l) => `${named.suite}:${l}`), heads: languages },
					...DOMAINS.map((domain) => ({
						title: domain,
						keys: languages.map((l) => `${named.suite}:${l}:${domain}`),
						heads: languages
					}))
				]
			: [
					{
						title: named.suite,
						keys: board.columns.map((c) => c.key),
						heads: board.columns.map((c) => suiteLabel(c.key, c.scale).name)
					}
				]
	);
</script>

<div class="flex flex-wrap items-start gap-x-8 gap-y-5">
	{#each tables as { title, keys, heads } (title)}
		<table class="border-collapse text-small tabular-nums">
			<thead>
				<tr class="text-muted-foreground">
					<th class="w-40 pb-1 text-left font-medium text-foreground capitalize">{title}</th>
					{#each keys as key, i (key)}
						<th
							class="w-18 px-1 pb-1 text-center font-normal"
							class:text-foreground={key === named.key}
							title={key}>{heads[i]}</th
						>
					{/each}
				</tr>
			</thead>
			<tbody>
				{#each board.rows as row (`${row.project}/${row.run}/${row.step}`)}
					<tr class="h-7 border-t border-divider">
						<td class="max-w-40 truncate pr-3" title={row.name}>{modelName(row)}</td>
						{#each keys as key (key)}
							{@const cell = row.cells[key]}
							{@const scale = columns[key]?.scale ?? null}
							<td
								class="px-1 text-center"
								class:text-faint={cell?.value == null}
								style:background-color={cell?.heat == null
									? null
									: `color-mix(in srgb, var(--primary) ${Math.round(4 + 32 * cell.heat)}%, var(--background))`}
							>
								{formatScore(cell?.value, scale === 'accuracy' ? 'acc' : (scale ?? 'score'))}
							</td>
						{/each}
					</tr>
				{/each}
			</tbody>
		</table>
	{/each}
</div>
