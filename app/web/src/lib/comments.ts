import { formatX, formatXValue, resolveAxis } from '#lib/chart/axes.ts';
import { projectUrl } from '#lib/data/cache.ts';
import { t } from '#lib/i18n/index.ts';
import { isCustomPanel } from '#lib/workspace/layout.ts';

/** The place on an element a thread is about. */
export type CommentPoint =
	/** One run's line of a metric, at a history row (`_step`; a system metric's `_runtime`). */
	| { kind: 'step'; run: string; metric: string; step: number }
	/** A range of a plot's x axis (its id: `_step`, `_runtime`, a metric), over all its lines. */
	| { kind: 'range'; axis: string; start: number; end: number }
	/** A run's row in a table of runs. */
	| { kind: 'run'; run: string }
	/** Any other table's row, by its key. */
	| { kind: 'row'; row: string };

/** What a thread is attached to: an element of a page, by an id that stays, and a point on it. */
export interface CommentAnchor {
	/** `runs`, `run/<id>` or `group/<id>`: see `commentsPage`. */
	page: string;
	/** `panel/<panel id>`, or a table's own id (`runs`, `results/suites`). */
	element: string;
	point: CommentPoint | null;
}

export interface CommentAuthor {
	id: number;
	name: string;
	avatar_url: string | null;
}

export interface Comment {
	id: number;
	/** Null once their account is deleted. */
	author: CommentAuthor | null;
	body: string;
	created_at: number;
	can_delete: boolean;
}

export interface CommentThread {
	id: number;
	anchor: CommentAnchor;
	/** The anchored run's name now; null when the anchor names no run, or it is gone. */
	run_name: string | null;
	/** The run it was about no longer exists in the project. */
	detached: boolean;
	resolved: boolean;
	can_resolve: boolean;
	comments: Comment[];
}

/** A page's threads, and what the viewer may do there. */
export interface PageComments {
	threads: CommentThread[];
	can_write: boolean;
	/** `owner/name` on GitHub, where the project's owner set one. */
	issue_repo: string | null;
}

export const commentsUrl = (entity: string, project: string, op = '') =>
	`${projectUrl(entity, project)}/comments${op && `/${op}`}`;

/** The page of a project that comments are listed by, or null where there are none. */
export function commentsPage(
	route: string | null,
	params: Partial<Record<string, string>>
): string | null {
	if (route === '/(app)/[entity]/[project]') return 'runs';
	if (route === '/(app)/[entity]/[project]/runs/[run]') return `run/${params.run}`;
	if (route === '/(app)/[entity]/[project]/groups/[group]') return `group/${params.group}`;
	return null;
}

const PANEL = 'panel/';
/** A panel's element id, or null for one its viewer added: nobody else has it to comment on. */
export const panelElement = (id: string) => (isCustomPanel(id) ? null : PANEL + id);
/** The panel an element id names, or null for a table's. */
export const panelOf = (element: string) =>
	element.startsWith(PANEL) ? element.slice(PANEL.length) : null;

/** By field: the database keeps a point's keys in an order of its own. */
export function samePoint(a: CommentPoint | null, b: CommentPoint | null) {
	if (!a || !b) return a === b;
	const other = new Map<string, unknown>(Object.entries(b));
	const fields = Object.entries(a);
	return fields.length === other.size && fields.every(([k, v]) => other.get(k) === v);
}

/** Groups pins that would cover each other: each joins the first group within `size` of it. */
export function clusters<T extends { x: number; y: number }>(pins: readonly T[], size: number) {
	const groups: T[][] = [];
	for (const pin of pins) {
		const near = groups.find(
			([first]) => Math.abs(first.x - pin.x) < size && Math.abs(first.y - pin.y) < size
		);
		if (near) near.push(pin);
		else groups.push([pin]);
	}
	return groups;
}

/** What a table's id reads as; a table added later without one here shows its id. */
const TABLES = {
	runs: 'comments.runsTable',
	evals: 'comments.evalsTable',
	'results/suites': 'comments.suitesTable',
	'results/tasks': 'comments.tasksTable'
} as const;

/** What a point says after its element's name: `my-run · Step 1,200`, `Step 100 – 250`. */
export function pointLabel(element: string, point: CommentPoint | null, runName?: string | null) {
	switch (point?.kind) {
		case undefined:
			return null;
		case 'row':
			return point.row;
		case 'range': {
			const axis = resolveAxis(point.axis, 'history', null);
			return `${formatX(axis, point.start)} – ${formatXValue(axis, point.end)}`;
		}
		case 'run':
			return runName ?? point.run;
		case 'step': {
			// System metrics are sampled at a runtime, not a step.
			const x = element.startsWith(`${PANEL}system:`) ? '_runtime' : '_step';
			const at = formatX(resolveAxis(x, 'history', null), point.step);
			return `${runName ?? point.run} · ${at}`;
		}
	}
}

/** Where a thread is, in words: its element (`title` when the caller knows it better) and point. */
export function whereOf(element: string, point: CommentPoint | null, runName?: string | null) {
	const of =
		panelOf(element) ??
		(Object.hasOwn(TABLES, element) ? t(TABLES[element as keyof typeof TABLES]) : element);
	const at = pointLabel(element, point, runName);
	return at ? `${of} · ${at}` : of;
}

/** The longest URL GitHub takes, with room to spare: past about 8 KB it answers 414. */
const MAX_ISSUE_URL = 7500;

/**
 * GitHub's new-issue page, filled in with a thread: nothing is created until its reader sends it.
 * A long thread is cut so the URL fits, always keeping the link back.
 */
export function issueUrl(repo: string, thread: CommentThread, where: string, link: string) {
	// Names are text here: one could hold a link of its own.
	const plain = (name: string) => name.replace(/[\\`*_[\]<>~|]/g, '\\$&');
	const said = thread.comments
		.map((c) => `**${plain(c.author?.name ?? t('comments.deletedUser'))}**\n\n${c.body}`)
		.join('\n\n');
	const first = [...thread.comments[0].body.split('\n', 1)[0]];
	const title = first.length > 80 ? `${first.slice(0, 79).join('')}…` : first.join('');
	const url = (text: string) =>
		`https://github.com/${repo}/issues/new?${new URLSearchParams({
			title,
			body: `${text}\n\n[${plain(where)}](${link})`
		})}`;
	const whole = url(said);
	if (whole.length <= MAX_ISSUE_URL) return whole;
	// The most characters (never half of one) that fit.
	const chars = [...said];
	let [fits, over] = [0, chars.length];
	while (over - fits > 1) {
		const mid = (fits + over) >> 1;
		if (url(`${chars.slice(0, mid).join('')}…`).length <= MAX_ISSUE_URL) fits = mid;
		else over = mid;
	}
	return url(`${chars.slice(0, fits).join('')}…`);
}
