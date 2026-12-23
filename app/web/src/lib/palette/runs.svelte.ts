/**
 * What a page of runs offers the palette: its runs to jump to, its views, the selection (tag
 * it, add it to a group, compare two) and Compare, step by step. The page that owns the state
 * registers them (`selectionCommands`, `pickSource`, `compareSource`, `viewSource`,
 * `runsSource`).
 */
import type {
	CommandItem,
	IconName,
	Level,
	PaletteController,
	PaletteSource
} from '@cerulean-works/ui';
import { page } from '$app/state';
import { compareHref } from '#lib/evals.ts';
import type { GroupList } from '#lib/groups.ts';
import { t } from '#lib/i18n/index.ts';
import type { ItemSuites, RunChoice } from '#lib/types.ts';
import { ORDER } from './context.svelte.ts';
import { getJson, runItem, stateColor } from './levels.ts';

/** A run the palette compares, with its job type: two eval runs go on to their benchmarks. */
export interface PaletteRun {
	entity: string;
	project: string;
	id: string;
	label: string;
	job: string | null;
}

/** The project in view, whose runs Compare lists first (the org's join as the search grows). */
export interface PaletteCompare {
	entity: string;
	project: string;
}

/** The runs selected on the page, and what the palette can do to them. */
export interface PaletteSelection {
	count: number;
	/** Each tag: how many of the selected runs have it, and how many runs in the project. */
	tags: () => { tag: string; on: number; runs: number }[];
	tag: (tag: string, on: boolean) => void;
	/** Takes a tag off every run in the project that has it. */
	deleteTag: (tag: string) => void;
	/** The project's saved groups, when it has them. */
	groups: () => { id: number; name: string; color: string }[] | null;
	addToGroup: (id: number) => void;
	/** Opens the New group form for them, with a name typed in the palette when there is one. */
	newGroup: (name?: string) => void;
	/** Two runs, to compare (two eval runs on a benchmark picked next). */
	pair: { a: PaletteRun; b: PaletteRun } | null;
	/** Puts them on the org leaderboard, or takes them off when all are on it (E25); null for
	 * runs without eval scores. */
	leaderboard: { pinned: boolean; run: () => void } | null;
	/** Edit, Move and Delete, each with its keymap id (`run-move`), last in the section. */
	actions: {
		id: string;
		label: string;
		icon: IconName;
		shortcut: string;
		run: () => void;
		danger?: boolean;
	}[];
}

/** The page's runs, to tick in the palette: ticking selects them in the table too. */
export interface PalettePick {
	runs: () => { id: string; label: string; state: string; on: boolean }[];
	toggle: (id: string) => void;
}

/** One of the page's views, to switch to. */
export interface PaletteView {
	label: string;
	key: string;
	set: () => void;
	on?: boolean;
	/** Ways the view lays out (Visualize: side by side or stacked), each a row of its own. */
	layouts?: { label: string; stacked: boolean; set: () => void; on: boolean }[];
}

/**
 * The runs on the page, to jump to, each with its project beside it. `runs` is read when the
 * palette lists its rows, so a live page's ticks don't register the source again.
 */
export function runsSource(
	runs: () => { label: string; href: string; project: string }[]
): PaletteSource {
	return {
		id: 'runs',
		order: ORDER.runs,
		items: () => {
			const shell = page.data.shell;
			const org = shell?.access === 'public' ? null : (shell?.org ?? null);
			return runs().map((r): CommandItem => {
				const id = r.href.slice(r.href.lastIndexOf('/') + 1);
				return org
					? runItem(org, r.project, id, r.label, undefined, r.project)
					: {
							id: r.href,
							label: r.label,
							group: t('common.runs'),
							href: r.href,
							keywords: [r.project],
							detail: r.project,
							icon: 'activity'
						};
			});
		}
	};
}

const VIEW_ICONS: Record<string, IconName> = { t: 'table', v: 'columns-2', c: 'chart-line' };
/** The views' English names, and their layouts', which find them in every language. */
const VIEW_WORDS: Record<string, string> = { t: 'table', v: 'visualize', c: 'charts' };
const layoutWords = (stacked: boolean) => (stacked ? ['stacked'] : ['side', 'by']);

/** The page's views as one row, View…, which opens them: typing a view's name finds it. */
export function viewSource(views: PaletteView[]): PaletteSource {
	const level: Level = {
		id: 'view',
		label: t('common.view'),
		items: () =>
			views.flatMap((v): CommandItem[] =>
				v.layouts
					? v.layouts.map((l, i) => ({
							id: `${v.key}/${l.stacked ? 'stacked' : 'side'}`,
							label: `${v.label} · ${l.label}`,
							group: t('common.view'),
							keywords: [v.label, l.label, VIEW_WORDS[v.key], ...layoutWords(l.stacked)],
							run: l.set,
							keys: i === 0 ? v.key.toUpperCase() : undefined,
							icon: l.stacked ? 'rows-2' : VIEW_ICONS[v.key],
							detail: l.on ? t('palette.now') : undefined
						}))
					: [
							{
								id: v.key,
								label: v.label,
								group: t('common.view'),
								keywords: [VIEW_WORDS[v.key]],
								run: v.set,
								keys: v.key.toUpperCase(),
								icon: VIEW_ICONS[v.key],
								detail: v.on ? t('palette.now') : undefined
							}
						]
			)
	};
	const now = views.find((v) => v.on);
	return {
		id: 'views',
		order: ORDER.views,
		items: () => [
			{
				id: 'view',
				label: t('palette.viewMore'),
				group: t('palette.thisPage'),
				keywords: [
					'view',
					'show',
					'layout',
					...views.flatMap((v) => [
						v.label.toLowerCase(),
						VIEW_WORDS[v.key],
						...(v.layouts ?? []).flatMap((l) => [l.label, ...layoutWords(l.stacked)])
					])
				],
				icon: VIEW_ICONS[now?.key ?? 't'] ?? 'table',
				detail: now?.label,
				level: () => level
			}
		]
	};
}

// ---- The selection ------------------------------------------------------------------------

/** The selection the page holds now: the levels read it as they are drawn, so they follow it. */
let selection = $state.raw<PaletteSelection | null>(null);
/** Tags ticked or not here, ahead of the page reading the runs again. */
let tagged = $state<Record<string, boolean>>({});
/** The tag a first ⌃X asked to delete; any other key lets it go. */
let deleting = $state<string | null>(null);

/** The selection's tags: every tag of the project, ticked where all the runs have it. */
const tagLevel = (): Level => ({
	id: 'tags',
	label: t('common.tags'),
	checklist: true,
	opened: () => (tagged = {}),
	items: (query) => {
		const sel = selection;
		if (!sel) return [];
		const list = sel.tags();
		const names = new Set([...list.map((t) => t.tag), ...Object.keys(tagged)]);
		const set = (tag: string, on: boolean) => {
			tagged[tag] = on;
			sel.tag(tag, on);
		};
		const rows = [...names].sort().map((tag): CommandItem => {
			const found = list.find((t) => t.tag === tag);
			const on = found?.on ?? 0;
			const runs = found?.runs ?? 0;
			const checked = tagged[tag] ?? on === sel.count;
			return {
				id: tag,
				label: tag,
				group: t('common.tags'),
				checked,
				// ⌃X deletes the tag from the whole project (Enter only unticks): asked once,
				// as the row, then a second ⌃X does it.
				remove: () => {
					if (deleting !== tag) return void (deleting = tag);
					deleting = null;
					delete tagged[tag];
					sel.deleteTag(tag);
				},
				removeLabel: deleting === tag ? t('common.delete') : t('palette.deleteTag'),
				danger: deleting === tag,
				detail:
					deleting === tag
						? t('palette.deleteTagAgain', { n: runs })
						: tagged[tag] === undefined && on > 0 && on < sel.count
							? t('palette.someOf', { n: on, total: sel.count })
							: undefined,
				toggle: () => set(tag, !checked)
			};
		});
		// A tag typed that isn't one yet: Create, the list's last row.
		const typed = query.trim();
		if (typed && !/[\s,]/.test(typed) && !names.has(typed))
			rows.push({
				id: 'create',
				label: t('palette.createTag', { name: typed }),
				group: t('common.tags'),
				create: true,
				checked: false,
				toggle: () => set(typed, true)
			});
		return rows;
	}
});

/** The project's groups, to add the selection to; New group… names one. */
const groupLevel = (): Level => ({
	id: 'group',
	label: t('common.group'),
	items: (query) => {
		const sel = selection;
		if (!sel) return [];
		const list = sel.groups() ?? [];
		const typed = query.trim();
		const rows = list.map((g): CommandItem => ({
			id: String(g.id),
			label: g.name,
			group: t('common.groups'),
			color: g.color,
			run: () => sel.addToGroup(g.id)
		}));
		// A name no group has: Create, the list's last row.
		if (typed && !list.some((g) => g.name.toLowerCase() === typed.toLowerCase()))
			rows.push({
				id: 'create',
				label: t('palette.createGroup', { name: typed }),
				group: t('common.groups'),
				icon: 'plus',
				create: true,
				run: () => sel.newGroup(typed)
			});
		rows.push({
			id: 'new',
			label: t('palette.newGroup'),
			group: t('palette.more'),
			keywords: ['new', 'group'],
			icon: 'plus',
			run: () => sel.newGroup()
		});
		return rows;
	}
});

/**
 * The selection in the palette while runs are selected: Compare, Tag and Add to group lead its
 * top. Call it from the effect that reads the selection; what it returns takes them away.
 */
export function selectionCommands(palette: PaletteController, sel: PaletteSelection): () => void {
	selection = sel;
	const n = sel.count;
	const pair = sel.pair;
	const end = pair && pairEnd(pair.a, pair.b);
	const stop = palette.source({
		id: 'selected',
		order: ORDER.selected,
		items: () => [
			// Two eval runs: Enter, then Enter again on All benchmarks, or pick one. Any other
			// two: straight to their compare page.
			...(pair && end
				? [
						{
							id: 'compare',
							label: t('palette.compareSelected', { n }),
							group: t('palette.selected'),
							keywords: ['compare', 'diff', 'vs'],
							icon: 'git-compare-arrows',
							href: end.href,
							level: end.level
								? () => ({
										...benchmarkLevel(pair.a, pair.b),
										label: t('palette.versus', { a: pair.a.label, b: pair.b.label })
									})
								: undefined
						} satisfies CommandItem
					]
				: []),
			{
				id: 'tag',
				label: t('palette.tagSelected', { n }),
				group: t('palette.selected'),
				keywords: ['tags', 'label', 'tag', 'runs'],
				icon: 'tag',
				level: tagLevel
			},
			...(sel.groups()
				? [
						{
							id: 'group',
							label: t('palette.groupSelected', { n }),
							group: t('palette.selected'),
							keywords: ['group', 'add', 'runs'],
							icon: 'layers',
							level: groupLevel
						} satisfies CommandItem
					]
				: []),
			...(sel.leaderboard
				? [
						{
							id: 'leaderboard',
							label: t(sel.leaderboard.pinned ? 'palette.boardRemove' : 'palette.boardAdd', { n }),
							group: t('palette.selected'),
							keywords: ['leaderboard', 'pin', 'evals', 'add', 'remove'],
							icon: 'trophy',
							run: sel.leaderboard.run
						} satisfies CommandItem
					]
				: []),
			...sel.actions.map((a): CommandItem => ({
				...a,
				group: t('palette.selected'),
				keywords: [a.id]
			}))
		]
	});
	// Any key but ⌃X (and the modifiers on their way to it) lets a pending delete go. The
	// palette's field has no hook for other keys, so the window is listened to.
	const onkeydown = (e: KeyboardEvent) => {
		const ctrlX = e.ctrlKey && !e.metaKey && e.key.toLowerCase() === 'x';
		if (!ctrlX && !['Control', 'Shift', 'Alt', 'Meta'].includes(e.key)) deleting = null;
	};
	window.addEventListener('keydown', onkeydown, true);
	return () => {
		stop();
		window.removeEventListener('keydown', onkeydown, true);
		if (selection === sel) selection = null;
	};
}

/**
 * Tag runs… or Add runs to group… with nothing selected: tick the runs here (the table's
 * selection ticks with them), then go on to the tags or the groups.
 */
const pickLevel = (pick: PalettePick, then: 'tag' | 'group'): Level => ({
	id: `pick:${then}`,
	label: then === 'tag' ? t('palette.tagRuns') : t('palette.addToGroup'),
	checklist: true,
	items: () => {
		const runs = pick.runs();
		const n = runs.filter((r) => r.on).length;
		return [
			{
				id: 'next',
				label: n
					? then === 'tag'
						? t('palette.tagSelected', { n })
						: t('palette.groupSelected', { n })
					: t('palette.tickRunsFirst'),
				group: t('palette.next'),
				icon: then === 'tag' ? 'tag' : 'layers',
				level: n ? (then === 'tag' ? tagLevel : groupLevel) : undefined
			},
			...runs.map((r): CommandItem => ({
				id: r.id,
				label: r.label,
				group: t('common.runs'),
				keywords: [r.id],
				checked: r.on,
				toggle: () => pick.toggle(r.id)
			}))
		];
	}
});

/** With runs selected, the Selected rows tag them; these pick runs first. */
export function pickSource(pick: PalettePick): PaletteSource {
	return {
		id: 'pick',
		order: ORDER.pick,
		items: () => {
			if (selection) return [];
			const groups = (page.data.groups as GroupList | null | undefined)?.groups ?? [];
			return [
				{
					id: 'tag',
					label: t('palette.tagRunsMore'),
					group: t('palette.thisPage'),
					keywords: ['tags', 'label', 'tag', 'runs'],
					icon: 'tag',
					level: () => pickLevel(pick, 'tag')
				},
				...(groups.length
					? [
							{
								id: 'group',
								label: t('palette.addRunsToGroupMore'),
								group: t('palette.thisPage'),
								keywords: ['group', 'add', 'runs'],
								icon: 'layers',
								level: () => pickLevel(pick, 'group')
							} satisfies CommandItem
						]
					: [])
			];
		}
	};
}

// ---- Comparing two runs -------------------------------------------------------------------

const sidePath = (r: PaletteRun) => `${r.entity}/${r.project}/${r.id}`;

/**
 * Where a pair goes once B is picked: two eval runs on to their benchmarks, any other pair
 * straight to its compare page (which opens on the charts).
 */
const pairEnd = (a: PaletteRun, b: PaletteRun): Pick<CommandItem, 'href' | 'level'> =>
	a.job === 'eval' && b.job === 'eval'
		? { level: () => benchmarkLevel(a, b) }
		: { href: compareHref(a.entity, a.project, a.id, sidePath(b)) };

/**
 * Compare, step by step: run A, then B, then for two eval runs the benchmark. Any job type
 * here; from three letters on the org's other projects' runs join (`run-choices`), ranked
 * there, each marked with its project.
 */
const compareLevel = (c: PaletteCompare, a?: PaletteRun): Level => ({
	id: `compare:${c.entity}/${c.project}/${a ? sidePath(a) : ''}`,
	label: a ? t('palette.versusNext', { a: a.label }) : t('palette.compare'),
	searched: true,
	async load(q, signal) {
		const base = `/api/projects/${encodeURIComponent(c.entity)}/${encodeURIComponent(c.project)}`;
		const { runs } = await getJson<{ runs: RunChoice[] }>(
			`${base}/run-choices?${new URLSearchParams({ q })}`,
			signal
		);
		return runs
			.map((r) => ({
				side: {
					entity: r.entity,
					project: r.project,
					id: r.id,
					label: r.display_name ?? r.id,
					job: r.job_type
				},
				state: r.state
			}))
			.filter(({ side }) => !a || sidePath(side) !== sidePath(a))
			.map(({ side, state }): CommandItem => ({
				id: sidePath(side),
				label: side.label,
				group: a ? t('palette.runB') : t('palette.runA'),
				keywords: [side.id, side.project],
				color: stateColor(state),
				detail: side.entity !== c.entity || side.project !== c.project ? side.project : undefined,
				...(a ? pairEnd(a, side) : { level: () => compareLevel(c, side) })
			}));
	}
});

/** The benchmarks both runs scored, each a way into their compare page. */
function benchmarkLevel(a: PaletteRun, b: PaletteRun): Level {
	const href = compareHref(a.entity, a.project, a.id, sidePath(b));
	const base = `/api/projects/${encodeURIComponent(a.entity)}/${encodeURIComponent(a.project)}`;
	const suites = `${base}/runs/${encodeURIComponent(a.id)}/items/suites?with=${encodeURIComponent(sidePath(b))}`;
	return {
		id: `benchmarks:${sidePath(a)}/${sidePath(b)}`,
		label: b.label,
		// The squares take Flock seconds for a pair it hasn't kept: started as the list opens,
		// so the compare page finds them done or under way. Never read ahead: Flock draws
		// one pair's squares at a time.
		opened: () => void fetch(suites).catch(() => {}),
		async load(_, signal) {
			// The names alone, from the results files: the squares aren't needed to list them.
			const found = await getJson<ItemSuites>(`${suites}&names=true`, signal).catch(() => null);
			return [
				{
					id: 'all',
					label: t('palette.allBenchmarks'),
					group: t('palette.compare'),
					keywords: ['all', 'benchmarks'],
					href,
					icon: 'git-compare-arrows'
				},
				...(found?.suites ?? []).flatMap((suite) =>
					suite.tasks.map((task): CommandItem => ({
						id: task,
						label: task,
						group: suite.suite,
						keywords: [suite.suite],
						href: `${href}&task=${encodeURIComponent(task)}`,
						icon: 'list-checks'
					}))
				)
			];
		}
	};
}

/** Compare…: two runs chosen in the palette, the project's first. */
export function compareSource(c: PaletteCompare): PaletteSource {
	return {
		id: 'compare',
		order: ORDER.compare,
		items: () => [
			{
				id: 'compare',
				label: t('palette.compareMore'),
				group: t('palette.thisPage'),
				keywords: ['compare', 'diff', 'versus', 'vs', 'evals'],
				icon: 'git-compare-arrows',
				level: () => compareLevel(c)
			}
		]
	};
}
