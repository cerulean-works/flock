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

<!-- The tables share the page's width: three abreast on a wide screen, fewer as it narrows; a
     tier's one table takes it all. -->
<div
	class={[
		'grid items-start gap-x-12 gap-y-10 overflow-x-auto',
		languages.length && 'grid-cols-[repeat(auto-fit,minmax(20rem,1fr))]'
	]}
>
	{#each tables as { title, keys, heads } (title)}
		<!-- A tier's one table keeps its columns readable on a phone and scrolls sideways. -->
		<table
			class={[
				'w-full table-fixed border-collapse text-body tabular-nums',
				!languages.length && 'min-w-232'
			]}
		>
			<thead>
				<tr class="text-muted-foreground">
					<th class="pb-2.5 text-left font-medium text-foreground capitalize">{title}</th>
					{#each keys as key, i (key)}
						<th
							class={[
								'px-2 pb-2.5 text-center align-bottom font-normal',
								languages.length ? 'w-24' : 'w-[7.5%]'
							]}
							class:text-foreground={key === named.key}
							title={key}>{heads[i]}</th
						>
					{/each}
				</tr>
			</thead>
			<tbody>
				{#each board.rows as row (`${row.project}/${row.run}/${row.step}`)}
					<tr class="h-10 border-t border-divider">
						<td class="truncate pr-4" title={row.name}>{modelName(row)}</td>
						{#each keys as key (key)}
							{@const cell = row.cells[key]}
							{@const scale = columns[key]?.scale ?? null}
							<td
								class="px-2 text-center"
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
