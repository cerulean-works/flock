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
	import type { Attachment } from 'svelte/attachments';
	import { SvelteSet } from 'svelte/reactivity';
	import { Icon, heatFill, hint } from '@cerulean-works/ui';
	import { suiteLabel } from '#lib/eval-table.ts';
	import { formatScore } from '#lib/evals.ts';
	import { t } from '#lib/i18n/index.ts';
	import { modelName, type Board } from '#lib/leaderboard.ts';

	/** `suite` names the tables; `key` is the column the rows start ordered by, or null for the
	 * order Flock sent. Both are plain strings, so a reload of the board keeps a clicked sort. */
	let {
		board,
		suite: of,
		key: start
	}: { board: Board; suite: string; key: string | null } = $props();

	// Code has no task of its own yet: until one joins `mathematics`, the table is the math score.
	const DOMAINS = [
		{ title: t('leaderboard.commonsense'), part: 'commonsense' },
		{ title: t('leaderboard.reading'), part: 'reading' },
		{ title: t('leaderboard.knowledge'), part: 'knowledge' },
		{ title: t('leaderboard.mathAndCode'), part: 'mathematics' }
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
				return suite === of && DOMAINS.some((d) => d.part === domain) && !rest.length
					? [language]
					: [];
			})
		)
	]);
	const nameOf = (key: string) => suiteLabel(key, columns[key]?.scale ?? null).name;
	/** The suites under a column; for one with no score of its own (PALOMA before eval scored it), those named under it. */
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
					byLanguage(t('leaderboard.overall'), (l) => `${of}:${l}`),
					...DOMAINS.map(({ title, part }) => byLanguage(title, (l) => `${of}:${l}:${part}`)),
					{
						title: t('leaderboard.bitsPerByte'),
						columns: [
							{ key: 'paloma', head: 'en' },
							{ key: 'tw_text', head: 'zh' }
						]
					}
				]
			: [
					{
						// The section's heading names the suite: the column names what its rows are.
						title: t('evals.model'),
						columns: board.columns.map((c) => ({ key: c.key, head: nameOf(c.key) }))
					}
				]
		).map(({ title, columns: tops }) => {
			// An opened column is followed by the suites under it, named in full; one already a column
			// of the table isn't drawn twice.
			const own = new Set(tops.map((top) => top.key));
			const shown = tops.flatMap((top) => [
				{ ...top, parts: under(top.key).length, held: opened.has(top.key) },
				...(opened.has(top.key)
					? under(top.key)
							.filter((key) => !own.has(key))
							.map((key) => ({ key, head: nameOf(key), parts: 0, held: false }))
					: [])
			]);
			return { title, shown, wide: !languages.length || shown.length > tops.length };
		})
	);

	// A header orders every table of the board by its column, best first, then worst first; rows
	// the column doesn't rank keep Flock's order (the key column's) below the ranked.
	let sort = $derived<{ key: string | null; best: boolean }>({ key: start, best: true });
	const sortBy = (key: string) =>
		(sort = sort.key === key ? { key, best: !sort.best } : { key, best: true });
	const rows = $derived.by(() => {
		const rankOf = (row: (typeof board.rows)[number]) =>
			(sort.key === null ? null : row.cells[sort.key]?.rank) ?? null;
		const ranked = board.rows.filter((row) => rankOf(row) !== null);
		ranked.sort((a, b) => (rankOf(a)! - rankOf(b)!) * (sort.best ? 1 : -1));
		return [...ranked, ...board.rows.filter((row) => rankOf(row) === null)];
	});

	// A wide table's frame is as tall as its header and first ten rows, so no row shows cut, and
	// it scrolls with no bar, settling on whole rows under the header: its right and bottom edges
	// fade while more lies that way.
	const frame: Attachment<HTMLElement> = (el) => {
		const update = () => {
			const next = el.querySelectorAll<HTMLElement>('tbody tr')[10];
			el.style.maxHeight = next ? `${next.offsetTop}px` : '';
			el.style.scrollPaddingTop = `${el.querySelector('thead')!.offsetHeight}px`;
			el.toggleAttribute('data-right', el.scrollLeft + el.clientWidth < el.scrollWidth - 1);
			el.toggleAttribute('data-below', el.scrollTop + el.clientHeight < el.scrollHeight - 1);
		};
		update();
		el.addEventListener('scroll', update, { passive: true });
		const resized = new ResizeObserver(update);
		resized.observe(el);
		resized.observe(el.firstElementChild!);
		return () => {
			el.removeEventListener('scroll', update);
			resized.disconnect();
		};
	};

	// An opened column is held beside the models while its parts scroll under it, and the next
	// opened column slides over it in turn. It reads as a layer above: its numbers at full
	// strength, and a short fade of the page's own colour over what passes under.
	const HELD =
		'sticky left-(--models) z-1 bg-background font-medium text-foreground after:pointer-events-none after:absolute after:inset-y-0 after:left-full after:w-8 after:bg-linear-to-r after:from-background after:to-transparent';
</script>

<!-- Three tables abreast on a wide screen, fewer as it narrows. A tier's one table, or one with
     an opened column, takes the row and scrolls both ways inside its own frame when its columns
     don't fit, with the models and the header held in place. -->
<!-- `--short-models` is the models' column of a short table: its share of the row less two 6rem
     columns. A wide table's models' column never gets narrower, so its scores start where theirs do. -->
<div
	class="@container grid items-start gap-x-12 gap-y-10 [--short-models:calc(100cqw-12rem)] md:grid-cols-2 md:[--short-models:calc((100cqw-3rem)/2-12rem)] xl:grid-cols-3 xl:[--short-models:calc((100cqw-6rem)/3-12rem)]"
>
	{#each tables as { title, shown, wide } (title)}
		<!-- Every score column is 6rem, as in the short tables. A wide table names its models in
		     what its columns leave, never under a short table's; past that it scrolls. -->
		<div
			class={[
				'min-w-0',
				wide &&
					'col-span-full snap-y snap-mandatory [scrollbar-width:none] overflow-auto data-below:mask-b-from-[calc(100%-2.5rem)] data-right:mask-r-from-[calc(100%-2.5rem)] [&::-webkit-scrollbar]:hidden'
			]}
			{@attach wide ? frame : undefined}
			style:--models={wide
				? `max(var(--short-models), calc(100cqw - ${6 * shown.length}rem))`
				: undefined}
		>
			<table
				class="w-full table-fixed border-collapse text-body tabular-nums"
				style:min-width={wide ? `calc(var(--models) + ${6 * shown.length}rem)` : null}
			>
				<thead class={[wide && 'sticky top-0 z-2 bg-background']}>
					<tr class="text-muted-foreground">
						<th
							class={[
								'pb-2.5 text-left align-bottom font-medium text-foreground',
								wide && 'sticky left-0 z-1 w-(--models) bg-background pr-4'
							]}>{title}</th
						>
						{#each shown as { key, head, parts, held } (key)}
							<th
								class={[
									'w-24 px-2 pb-2.5 align-bottom font-normal',
									held && 'sticky left-(--models) z-1 bg-background'
								]}
								aria-sort={sort.key !== key ? undefined : sort.best ? 'descending' : 'ascending'}
							>
								<!-- The name in full, over two lines if it must; the suite's key on hover. -->
								<div class="flex min-w-0 items-end justify-center">
									<button
										type="button"
										class={[
											'min-w-0 text-balance wrap-anywhere hover:text-foreground',
											sort.key === key && 'text-foreground'
										]}
										{@attach hint(head === key ? key : `${head} (${key})`)}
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
											class="flex-none hover:text-foreground"
											aria-expanded={opened.has(key)}
											aria-label={opened.has(key)
												? t('leaderboard.closeColumn', { column: key })
												: t('leaderboard.openColumn', { column: key })}
											title={opened.has(key)
												? t('leaderboard.hideUnder', { n: parts, column: key })
												: t('leaderboard.showUnder', { n: parts, column: key })}
											onclick={() => toggle(key)}
										>
											<Icon
												name={opened.has(key) ? 'chevron-left' : 'chevron-right'}
												size="xs"
												class="inline"
											/>
										</button>
									{/if}
								</div>
							</th>
						{/each}
					</tr>
				</thead>
				<tbody>
					{#each rows as row (`${row.project}/${row.run}/${row.step}`)}
						<tr class="h-10 snap-start border-t border-divider">
							<td class={['pr-4', wide && 'sticky left-0 z-1 bg-background']} title={row.name}
								><span class="block truncate">{modelName(row)}</span></td
							>
							{#each shown as { key, held } (key)}
								{@const cell = row.cells[key]}
								{@const scale = columns[key]?.scale ?? null}
								<!-- The fill as a layer over the cell's own background, so a held column stays solid
								     over the columns that scroll under it. -->
								{@const fill = heatFill(cell?.heat ?? null)}
								<td
									class={['px-2 text-center', cell?.value == null && 'text-faint', held && HELD]}
									style:background-image={fill ? `linear-gradient(${fill}, ${fill})` : undefined}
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
