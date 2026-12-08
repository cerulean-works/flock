<script lang="ts">
	/**
	 * A board at a glance (041): one short heat table per domain, each a model column and one
	 * column per language, so a reader skims a domain across languages. The domains are the team's
	 * (commonsense, reading, knowledge, math and code), in one order on every board, and the last
	 * table is the fit to plain text in bits per byte: TW Text and PALOMA's sources. A domain a
	 * suite doesn't score yet stays, empty. A suite with no `<suite>:<language>:<domain>` parts (a
	 * tier of bits per byte) is one table of its columns.
	 */
	import { Icon } from '@cerulean-works/ui';
	import { suiteLabel } from '#lib/eval-table.ts';
	import { formatScore } from '#lib/evals.ts';
	import { modelName, type Board, type NamedBoard } from '#lib/leaderboard.ts';

	let { board, named }: { board: Board; named: NamedBoard } = $props();

	// Code has no task of its own yet: until one joins `mathematics`, the table is the math score.
	const DOMAINS = [
		{ title: 'Commonsense', part: 'commonsense' },
		{ title: 'Reading', part: 'reading' },
		{ title: 'Knowledge', part: 'knowledge' },
		{ title: 'Math and code', part: 'mathematics' }
	];

	const columns = $derived({
		...board.suites,
		...Object.fromEntries(board.columns.map((c) => [c.key, c]))
	});
	/** The languages the suite splits into: the middle part of each of its domain suites. */
	const languages = $derived([
		...new Set(
			Object.keys(columns).flatMap((key) => {
				const [suite, language, domain, ...rest] = key.split(':');
				return suite === named.suite && DOMAINS.some((d) => d.part === domain) && !rest.length
					? [language]
					: [];
			})
		)
	]);
	const nameOf = (key: string) => suiteLabel(key, columns[key]?.scale ?? null).name;
	/** PALOMA has no one score: its sources stand beside TW Text. */
	const fit = $derived([
		'tw_text',
		...Object.keys(columns).filter((key) => /^paloma:[^:]+$/.test(key))
	]);
	const tables = $derived(
		languages.length
			? [
					{
						title: 'Overall',
						keys: languages.map((l) => `${named.suite}:${l}`),
						heads: languages,
						wide: false
					},
					...DOMAINS.map(({ title, part }) => ({
						title,
						keys: languages.map((l) => `${named.suite}:${l}:${part}`),
						heads: languages,
						wide: false
					})),
					{ title: 'Bits per byte', keys: fit, heads: fit.map(nameOf), wide: true }
				]
			: [
					{
						title: named.suite,
						keys: board.columns.map((c) => c.key),
						heads: board.columns.map((c) => nameOf(c.key)),
						wide: true
					}
				]
	);

	// A header orders every table of the board by its column, best first, then worst first; rows
	// the column doesn't rank keep Flock's order (the key column's) below the ranked.
	let sort = $derived({ key: named.key, best: true });
	const sortBy = (key: string) =>
		(sort = sort.key === key ? { key, best: !sort.best } : { key, best: true });
	const rows = $derived.by(() => {
		const rankOf = (row: (typeof board.rows)[number]) => row.cells[sort.key]?.rank ?? null;
		const ranked = board.rows.filter((row) => rankOf(row) !== null);
		ranked.sort((a, b) => (rankOf(a)! - rankOf(b)!) * (sort.best ? 1 : -1));
		return [...ranked, ...board.rows.filter((row) => rankOf(row) === null)];
	});
</script>

<!-- The tables share the page's width: three abreast on a wide screen, fewer as it narrows; a
     tier's one table takes it all. -->
<div
	class={[
		'grid items-start gap-x-12 gap-y-10 overflow-x-auto',
		languages.length && 'grid-cols-[repeat(auto-fit,minmax(20rem,1fr))]'
	]}
>
	{#each tables as { title, keys, heads, wide } (title)}
		<!-- A tier's one table keeps its columns readable on a phone and scrolls sideways. -->
		<table
			class={[
				'w-full table-fixed border-collapse text-body tabular-nums',
				wide && 'col-span-full min-w-232'
			]}
		>
			<thead>
				<tr class="text-muted-foreground">
					<th class="pb-2.5 text-left font-medium text-foreground">{title}</th>
					{#each keys as key, i (key)}
						<th
							class={[
								'px-2 pb-2.5 text-center align-bottom font-normal',
								wide ? 'w-[7.5%]' : 'w-24'
							]}
							aria-sort={sort.key !== key ? undefined : sort.best ? 'descending' : 'ascending'}
						>
							<button
								type="button"
								class={['hover:text-foreground', sort.key === key && 'text-foreground']}
								title={key}
								onclick={() => sortBy(key)}
							>
								{heads[i]}
								{#if sort.key === key}
									<Icon name={sort.best ? 'arrow-down' : 'arrow-up'} size="xs" class="inline" />
								{/if}
							</button>
						</th>
					{/each}
				</tr>
			</thead>
			<tbody>
				{#each rows as row (`${row.project}/${row.run}/${row.step}`)}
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
