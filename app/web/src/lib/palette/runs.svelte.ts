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
	layouts?: { label: string; set: () => void; on: boolean }[];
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
							group: 'Runs',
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

/** The page's views as one row, View…, which opens them: typing a view's name finds it. */
export function viewSource(views: PaletteView[]): PaletteSource {
	const level: Level = {
		id: 'view',
		label: 'View',
		items: () =>
			views.flatMap((v): CommandItem[] =>
				v.layouts
					? v.layouts.map((l, i) => ({
							id: `${v.key}/${l.label}`,
							label: `${v.label} · ${l.label}`,
							group: 'View',
							keywords: [v.label, l.label],
							run: l.set,
							keys: i === 0 ? v.key.toUpperCase() : undefined,
							icon: l.label === 'stacked' ? 'rows-2' : VIEW_ICONS[v.key],
							detail: l.on ? 'Now' : undefined
						}))
					: [
							{
								id: v.key,
								label: v.label,
								group: 'View',
								run: v.set,
								keys: v.key.toUpperCase(),
								icon: VIEW_ICONS[v.key],
								detail: v.on ? 'Now' : undefined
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
				label: 'View…',
				group: 'This page',
				keywords: [
					'view',
					'show',
					'layout',
					...views.flatMap((v) => [v.label.toLowerCase(), ...(v.layouts ?? []).map((l) => l.label)])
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
	label: 'Tags',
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
				group: 'Tags',
				checked,
				// ⌃X deletes the tag from the whole project (Enter only unticks): asked once,
				// as the row, then a second ⌃X does it.
				remove: () => {
					if (deleting !== tag) return void (deleting = tag);
					deleting = null;
					delete tagged[tag];
					sel.deleteTag(tag);
				},
				removeLabel: deleting === tag ? 'Delete' : 'Delete tag',
				danger: deleting === tag,
				detail:
					deleting === tag
						? `Delete from ${runs === 1 ? '1 run' : `${runs} runs`}? ⌃X again`
						: tagged[tag] === undefined && on > 0 && on < sel.count
							? `${on} of ${sel.count}`
							: undefined,
				toggle: () => set(tag, !checked)
			};
		});
		// A tag typed that isn't one yet: Create, the list's last row.
		const typed = query.trim();
		if (typed && !/[\s,]/.test(typed) && !names.has(typed))
			rows.push({
				id: 'create',
				label: `Create “${typed}”`,
				group: 'Tags',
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
	label: 'Group',
	items: (query) => {
		const sel = selection;
		if (!sel) return [];
		const list = sel.groups() ?? [];
		const typed = query.trim();
		const rows = list.map((g): CommandItem => ({
			id: String(g.id),
			label: g.name,
			group: 'Groups',
			color: g.color,
			run: () => sel.addToGroup(g.id)
		}));
		// A name no group has: Create, the list's last row.
		if (typed && !list.some((g) => g.name.toLowerCase() === typed.toLowerCase()))
			rows.push({
				id: 'create',
				label: `Create “${typed}”…`,
				group: 'Groups',
				icon: 'plus',
				create: true,
				run: () => sel.newGroup(typed)
			});
		rows.push({
			id: 'new',
			label: 'New group…',
			group: 'More',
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
	const what = sel.count === 1 ? 'run' : `${sel.count} runs`;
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
							label: `Compare ${what}…`,
							group: 'Selected',
							keywords: ['compare', 'diff', 'vs'],
							icon: 'git-compare-arrows',
							href: end.href,
							level: end.level
								? () => ({
										...benchmarkLevel(pair.a, pair.b),
										label: `${pair.a.label} vs ${pair.b.label}`
									})
								: undefined
						} satisfies CommandItem
					]
				: []),
			{
				id: 'tag',
				label: `Tag ${what}…`,
				group: 'Selected',
				keywords: ['tags', 'label'],
				icon: 'tag',
				level: tagLevel
			},
			...(sel.groups()
				? [
						{
							id: 'group',
							label: `Add ${what} to group…`,
							group: 'Selected',
							keywords: ['group'],
							icon: 'layers',
							level: groupLevel
						} satisfies CommandItem
					]
				: []),
			...(sel.leaderboard
				? [
						{
							id: 'leaderboard',
							label: sel.leaderboard.pinned
								? `Remove ${what} from leaderboard`
								: `Add ${what} to leaderboard`,
							group: 'Selected',
							keywords: ['leaderboard', 'pin', 'evals'],
							icon: 'trophy',
							run: sel.leaderboard.run
						} satisfies CommandItem
					]
				: []),
			...sel.actions.map((a): CommandItem => ({ ...a, group: 'Selected', keywords: [a.id] }))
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
	label: then === 'tag' ? 'Tag runs' : 'Add to group',
	checklist: true,
	items: () => {
		const runs = pick.runs();
		const n = runs.filter((r) => r.on).length;
		const what = n === 1 ? 'run' : `${n} runs`;
		return [
			{
				id: 'next',
				label: n
					? then === 'tag'
						? `Tag ${what}…`
						: `Add ${what} to group…`
					: 'Tick the runs first',
				group: 'Next',
				icon: then === 'tag' ? 'tag' : 'layers',
				level: n ? (then === 'tag' ? tagLevel : groupLevel) : undefined
			},
			...runs.map((r): CommandItem => ({
				id: r.id,
				label: r.label,
				group: 'Runs',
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
					label: 'Tag runs…',
					group: 'This page',
					keywords: ['tags', 'label'],
					icon: 'tag',
					level: () => pickLevel(pick, 'tag')
				},
				...(groups.length
					? [
							{
								id: 'group',
								label: 'Add runs to group…',
								group: 'This page',
								keywords: ['group'],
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
	label: a ? `${a.label} vs` : 'Compare',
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
				group: a ? 'Run B' : 'Run A',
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
					label: 'All benchmarks',
					group: 'Compare',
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
				label: 'Compare…',
				group: 'This page',
				keywords: ['compare', 'diff', 'versus', 'vs', 'evals'],
				icon: 'git-compare-arrows',
				level: () => compareLevel(c)
			}
		]
	};
}
