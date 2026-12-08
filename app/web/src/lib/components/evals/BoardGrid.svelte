<script lang="ts">
	/**
	 * A board at a glance (041): six short heat tables, three abreast, each a model column and one
	 * column per language, so a reader skims a domain across languages. They are the suite's
	 * overall score, the team's domains (commonsense, reading, knowledge, math and code) and last
	 * the fit to plain text in bits per byte (PALOMA for English, TW Text for Chinese), in one
	 * order on every board. A column a suite doesn't score yet stays, empty. A column opens to the
	 * suites under it, and its table then takes the row. A suite with no
	 * `<suite>:<language>:<domain>` parts (a tier of bits per byte) is one table of its columns.
	 */
	import { SvelteSet } from 'svelte/reactivity';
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
	/** The suites under a column; for one with no score of its own (PALOMA), those named under it. */
	const under = (key: string) =>
		columns[key]?.children.filter((child) => child in columns) ??
		Object.keys(columns).filter(
			(each) => each.startsWith(`${key}:`) && !each.includes(':', key.length + 1)
		);
	/** Columns opened to the suites under them. */
	const opened = new SvelteSet<string>();
	const toggle = (key: string) => (opened.has(key) ? opened.delete(key) : opened.add(key));

	const byLanguage = (title: string, keyOf: (language: string) => string) => ({
		title,
		columns: languages.map((language) => ({ key: keyOf(language), head: language }))
	});
	const tables = $derived(
		(languages.length
			? [
					byLanguage('Overall', (l) => `${named.suite}:${l}`),
					...DOMAINS.map(({ title, part }) =>
						byLanguage(title, (l) => `${named.suite}:${l}:${part}`)
					),
					{
						title: 'Bits per byte',
						columns: [
							{ key: 'paloma', head: 'en' },
							{ key: 'tw_text', head: 'zh' }
						]
					}
				]
			: [
					{
						title: named.suite,
						columns: board.columns.map((c) => ({ key: c.key, head: nameOf(c.key) }))
					}
				]
		).map(({ title, columns: tops }) => {
			// An opened column is followed by the suites under it, named in full, and is held beside
			// the models while they scroll by: `held` is its place among the held columns.
			let held = 0;
			const shown = tops.flatMap((top) => [
				{ ...top, parts: under(top.key).length, held: opened.has(top.key) ? held++ : null },
				...(opened.has(top.key)
					? under(top.key).map((key) => ({ key, head: nameOf(key), parts: 0, held: null }))
					: [])
			]);
			return { title, shown, held, wide: !languages.length || shown.length > tops.length };
		})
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

	/** Where a held column sticks: past the models (16rem) and the held columns before it (6rem each). */
	const heldAt = (held: number | null) => (held === null ? null : `${16 + 6 * held}rem`);

	// The last opened column held in place casts a fade, a darker shade of its own colour, over what
	// scrolls under it, so the layers read. `--fade` is that shade.
	const FADE =
		'after:pointer-events-none after:absolute after:inset-y-0 after:left-full after:w-6 after:bg-linear-to-r after:from-(--fade) after:to-transparent';
	const heatOf = (heat: number | null | undefined) =>
		heat == null
			? 'var(--background)'
			: `color-mix(in srgb, var(--primary) ${Math.round(4 + 32 * heat)}%, var(--background))`;
</script>

<!-- Three tables abreast on a wide screen, fewer as it narrows. A tier's one table, or one with
     an opened column, takes the row: its columns are as wide as their names, and it scrolls both
     ways inside its own frame with the models and the header held in place. -->
<div class="grid items-start gap-x-12 gap-y-10 md:grid-cols-2 xl:grid-cols-3">
	{#each tables as { title, shown, wide, held: holds } (title)}
		<div class={['min-w-0', wide && 'col-span-full max-h-128 overflow-auto']}>
			<table
				class={[
					'border-collapse text-body tabular-nums',
					wide ? 'w-max min-w-full' : 'w-full table-fixed'
				]}
			>
				<thead class={[wide && 'sticky top-0 z-2 bg-background']}>
					<tr class="text-muted-foreground">
						<th
							class={[
								'pb-2.5 text-left align-bottom font-medium text-foreground',
								wide && 'sticky left-0 z-1 w-64 max-w-64 min-w-64 bg-background pr-4'
							]}>{title}</th
						>
						{#each shown as { key, head, parts, held } (key)}
							<th
								class={[
									'px-2 pb-2.5 text-center align-bottom font-normal whitespace-nowrap',
									wide ? 'min-w-24' : 'w-24',
									held !== null && 'sticky z-1 w-24 bg-background',
									held === holds - 1 && FADE
								]}
								style:left={heldAt(held)}
								aria-sort={sort.key !== key ? undefined : sort.best ? 'descending' : 'ascending'}
							>
								<button
									type="button"
									class={['hover:text-foreground', sort.key === key && 'text-foreground']}
									title={key}
									onclick={() => sortBy(key)}
								>
									{head}
									{#if sort.key === key}
										<Icon name={sort.best ? 'arrow-down' : 'arrow-up'} size="xs" class="inline" />
									{/if}
								</button>
								{#if parts}
									<button
										type="button"
										class="hover:text-foreground"
										aria-expanded={opened.has(key)}
										aria-label="{opened.has(key) ? 'Close' : 'Open'} {key}"
										title="{opened.has(key) ? 'Hide' : 'Show'} the {parts} under {key}"
										onclick={() => toggle(key)}
									>
										<Icon
											name={opened.has(key) ? 'chevron-left' : 'chevron-right'}
											size="xs"
											class="inline"
										/>
									</button>
								{/if}
							</th>
						{/each}
					</tr>
				</thead>
				<tbody>
					{#each rows as row (`${row.project}/${row.run}/${row.step}`)}
						<tr class="h-10 border-t border-divider">
							<td
								class={['pr-4', wide && 'sticky left-0 z-1 max-w-64 bg-background']}
								title={row.name}><span class="block truncate">{modelName(row)}</span></td
							>
							{#each shown as { key, held } (key)}
								{@const cell = row.cells[key]}
								{@const scale = columns[key]?.scale ?? null}
								<td
									class={[
										'px-2 text-center',
										cell?.value == null && 'text-faint',
										held !== null && 'sticky z-1 bg-background',
										held === holds - 1 && FADE
									]}
									style:left={heldAt(held)}
									style:background-color={cell?.heat == null ? null : heatOf(cell.heat)}
									style:--fade={`color-mix(in srgb, var(--primary) ${Math.round(30 + 32 * (cell?.heat ?? 0))}%, var(--background))`}
								>
									{formatScore(cell?.value, scale === 'accuracy' ? 'acc' : (scale ?? 'score'))}
								</td>
							{/each}
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/each}
</div>
