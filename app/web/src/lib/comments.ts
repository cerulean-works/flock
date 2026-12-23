import { projectUrl } from '#lib/data/cache.ts';

/** The place on an element a thread is about. */
export type CommentPoint =
	/** One run's line of a metric, at a history row (`_step`; a system metric's `_runtime`). */
	| { kind: 'step'; run: string; metric: string; step: number }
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
export const panelElement = (id: string) => PANEL + id;
/** The panel an element id names, or null for a table's. */
export const panelOf = (element: string) =>
	element.startsWith(PANEL) ? element.slice(PANEL.length) : null;

export const samePoint = (a: CommentPoint | null, b: CommentPoint | null) =>
	JSON.stringify(a) === JSON.stringify(b);
