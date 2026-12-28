/**
 * The org's Evals section (035): its leaderboard of pinned runs, eval and training alike, and
 * the compare page every pair of runs opens on. Flock builds the board (one request); this
 * module names its rows and builds the section's links.
 */
import { resolve } from '$app/paths';
import type { ResolvedPathname } from '$app/types';
import { t } from '#lib/i18n/index.ts';
import type { Scale } from '#lib/eval-table.ts';
import { LIVE_STATES, type RunState } from '#lib/types.ts';

/** A cell as Flock ranks it: `heat` 0 is the column's worst, 1 its best. */
export interface BoardCell {
	value: number | null;
	rank: number | null;
	heat: number | null;
	other_hash: string | null;
}

export interface BoardColumn {
	/** A suite's name, or a task's metric as `<task>/<metric>`. */
	key: string;
	scale: Scale | null;
	hash: string | null;
	children: string[];
	/** A held-out suite or its task's metric (040): a column only when the headline names it,
	 * never in the mean rank. */
	heldout: boolean;
}

export interface BoardEntry {
	name: string;
	project: string;
	run: string;
	created_at: number;
	source: 'eval' | 'training';
	/** The run's state: a training row is still training only while it is live. */
	state: RunState;
	/** A training row's eval step; null for an eval run. */
	step: number | null;
	verified: boolean;
	settings: Record<string, unknown>;
	differs: string[];
	cells: Record<string, BoardCell>;
	pinned_by: { name: string; email?: string } | null;
	pinned_at: number;
	/** The boards its config names in `leaderboards`. */
	declared: string[];
	/** Whether a member added it to this board by hand: such a row can be removed. */
	added: boolean;
}

export interface BoardRow extends BoardEntry {
	model: string;
	mean_rank: number | null;
	older: BoardEntry[];
}

/**
 * A named board of the org (041): the runs that name it in their config or were added to it, on
 * its suite's columns, ordered by its key column.
 */
export interface NamedBoard {
	name: string;
	suite: string;
	/** A suite's name, or a task's metric as `<task>/<metric>`. */
	key: string;
}

export interface Board {
	/** The named board answered; null for the org's own, of pinned runs. */
	board: NamedBoard | null;
	/** The org's named boards, by name. */
	boards: NamedBoard[];
	columns: BoardColumn[];
	suites: Record<string, Omit<BoardColumn, 'key'>>;
	/** Every task's metric a row holds, by name: a column can be one, as it can be a suite. */
	metrics: string[];
	headline: string[] | null;
	mean_over: string[];
	/** The column the rows come in the order of: a named board's key column, or null for mean
	 * rank, as on the org's own board and on one whose key is a suite with no score of its own. */
	ordered_by: string | null;
	settings: Record<string, unknown> | null;
	rows: BoardRow[];
	other_settings: BoardRow[];
}

/** A pinned run, as a run's menu reads the board. */
export interface Pin {
	project: string;
	run: string;
	step: number | null;
}

/** The org's leaderboard, or one of its named boards. */
export const evalsHref = (org: string, board?: string | null) =>
	(resolve('/(app)/evals/[org]', { org }) +
		(board ? `?board=${encodeURIComponent(board)}` : '')) as ResolvedPathname;

/** One side of a comparison: `project/run`, with a training run's eval step after `@`. */
export interface Side {
	project: string;
	run: string;
	step?: number | null;
}

export const sideText = (s: Side) => `${s.project}/${s.run}${s.step != null ? `@${s.step}` : ''}`;

/** `project/run` or `project/run@step` back to a side; null for anything else. */
export function parseSide(text: string | null): Side | null {
	const m = text?.match(/^([^/@]+)\/([^/@]+)(?:@(\d+))?$/);
	if (!m) return null;
	return { project: m[1], run: m[2], step: m[3] === undefined ? null : Number(m[3]) };
}

/** The org's compare page for two runs (either may be missing: its picker opens). */
export function evalsCompareHref(org: string, a?: Side | null, b?: Side | null) {
	const page = resolve('/(app)/evals/[org]/compare', { org });
	const query = new URLSearchParams();
	if (a) query.set('a', sideText(a));
	if (b) query.set('b', sideText(b));
	const text = query.toString().replaceAll('%2F', '/').replaceAll('%40', '@');
	return (text ? `${page}?${text}` : page) as ResolvedPathname;
}

/**
 * A model as the board names it: a Hugging Face repo by its name (`Qwen/Qwen2.5-7B@<commit>`
 * is `Qwen2.5-7B`), a Flock model by its path and version (`flock:cerulean/canary-1b@1` is
 * `canary-1b@1`), a training run by its own name.
 */
export function modelName(entry: Pick<BoardEntry, 'name' | 'source'>): string {
	if (entry.source === 'training') return entry.name;
	const flockModel = entry.name.match(/^flock:(?:[^/]+\/)*([^/@]+)(@\d+)?/);
	if (flockModel) return `${flockModel[1]}${flockModel[2] ?? ''}`;
	return (
		entry.name
			.replace(/@[0-9a-f]{7,}$/, '')
			.split('/')
			.at(-1) ?? entry.name
	);
}

/** A step as the board writes it: 48000 is `48k`, 1500 is `1.5k`. */
export function stepText(step: number): string {
	if (step < 1000) return String(step);
	const k = step / 1000;
	return `${Number.isInteger(k) ? k : k.toFixed(1).replace(/\.0$/, '')}k`;
}

const DTYPES: Record<string, string> = {
	bfloat16: 'bf16',
	float16: 'fp16',
	float32: 'fp32'
};

/**
 * A training row's muted words after its name (E19), and the hint that says what they mean:
 * `@48k · in training` while the run is live, `@48k · in-loop` once it has stopped, and
 * `500 docs per task · bf16 · unverified`.
 */
export function trainingLabel(entry: BoardEntry): { text: string; hint: string } | null {
	if (entry.source !== 'training') return null;
	const limit = entry.settings.limit;
	const dtype = String(entry.settings.dtype ?? '').replace(/^torch\./, '');
	const parts = [
		typeof limit === 'number'
			? t('leaderboard.docsPerTask', { n: limit })
			: t('leaderboard.allDocs'),
		DTYPES[dtype] ?? dtype,
		entry.verified ? null : t('leaderboard.unverified')
	].filter(Boolean);
	// "In training" reads as "still training": a run that has stopped was scored in the loop.
	const when = LIVE_STATES.has(entry.state) ? t('leaderboard.inTraining') : t('leaderboard.inLoop');
	return {
		text: `${entry.step != null ? `@${stepText(entry.step)} · ` : ''}${when}`,
		hint: `${t('leaderboard.scoredAtStep', { step: entry.step })}\n${parts.join(' · ')}`
	};
}

/** The pins as `project/run` keys, for a run's menu. */
export const pinKeys = (pins: readonly Pin[]) => new Set(pins.map((p) => `${p.project}/${p.run}`));

/**
 * One side's eval scores on the compare page's Scores view (E23): an eval run's, or a training
 * run's in-loop ones at `step`, with the steps it evaluated at for its step picker.
 */
export interface SideScores {
	source: 'eval' | 'training' | null;
	/** Each suite's members, from the run's config (an eval run's, or a training run's
	 * `validation`). */
	members: Record<string, string[]>;
	step: number | null;
	steps: number[];
	values: Record<string, number>;
}

/**
 * The suites both sides score as accuracies, so the Scores view reads them as percents: a suite
 * whose every task (through its member suites) reports only `acc_*` metrics.
 */
export function accuracySuites(a: SideScores, b: SideScores): string[] {
	const members = { ...a.members, ...b.members };
	const values = { ...a.values, ...b.values };
	const tasksOf = (suite: string, seen = new Set<string>()): string[] =>
		(members[suite] ?? []).flatMap((m) => {
			if (seen.has(m)) return [];
			seen.add(m);
			return m in members ? tasksOf(m, seen) : [m];
		});
	return Object.keys(members).filter((suite) => {
		const tasks = tasksOf(suite);
		return (
			tasks.length > 0 &&
			tasks.every((t) => {
				const metrics = Object.keys(values).filter(
					(k) => k.startsWith(`${t}/`) && !k.endsWith('/docs_per_second')
				);
				return metrics.length > 0 && metrics.every((k) => /\/acc[^/]*$/.test(k));
			})
		);
	});
}

/** A pair the viewer compared, with the runs' names as they were then. */
export interface RecentPair {
	a: Side;
	b: Side;
	names: [string, string];
}

/** The viewer's recent comparisons in an org (E21), newest first, kept in this browser. */
const RECENT = 8;
const recentKey = (org: string) => `flock:recent-pairs:${org}`;

export function recentPairs(org: string): RecentPair[] {
	try {
		const raw = JSON.parse(localStorage.getItem(recentKey(org)) ?? '[]') as string[][];
		return raw.flatMap(([a, b, nameA, nameB]) => {
			const [x, y] = [parseSide(a), parseSide(b)];
			return x && y
				? [{ a: x, b: y, names: [nameA ?? x.run, nameB ?? y.run] as [string, string] }]
				: [];
		});
	} catch {
		return [];
	}
}

export function rememberPair(org: string, pair: RecentPair) {
	const row = [sideText(pair.a), sideText(pair.b), ...pair.names];
	try {
		const kept = recentPairs(org)
			.map((p) => [sideText(p.a), sideText(p.b), ...p.names])
			.filter(([x, y]) => !(x === row[0] && y === row[1]));
		localStorage.setItem(recentKey(org), JSON.stringify([row, ...kept].slice(0, RECENT)));
	} catch {
		// Private mode, or storage blocked: the page works without it.
	}
}
