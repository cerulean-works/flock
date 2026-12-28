import type { IconName } from '@cerulean-works/ui';
import { t } from '#lib/i18n/index.ts';
import { pins } from '#lib/leaderboard-pins.svelte.ts';
import { compareHref } from '#lib/evals.ts';
import type { Workspace } from './workspace.svelte.ts';

/** One thing to do to some runs, as a menu item or a button of the selection's bar. */
export interface RunAction {
	key: string;
	label: string;
	icon: IconName;
	/** A page to go to (Compare); otherwise `run`. */
	href?: string;
	run?: () => void;
	destructive?: boolean;
}

/**
 * The rows a row's menu acts on (its ⋯ or a right-click): the selection when the row is in a
 * selection of several, so two runs picked compare from either one's menu; the row alone
 * otherwise.
 */
export function menuRows(ws: Workspace, row: number): number[] {
	const rows = ws.selectedRows;
	return rows.length > 1 && rows.includes(row) ? rows : [row];
}

/**
 * Whether a run has eval scores the leaderboard can read (D253): an eval run, or a run that
 * logged in-loop evals (`eval/*`) or suite scores.
 */
export function evalScored(ws: Workspace, row: number): boolean {
	return ws.meta.columns.some((c, i) => {
		if (c.key === 'job_type') return ws.page.text[i]?.[row] === 'eval';
		if (!c.key.startsWith('summary.eval/') && !c.key.startsWith('summary.suites/')) return false;
		const value = ws.page.num[i]?.[row];
		return value != null && Number.isFinite(value);
	});
}

/**
 * Add to leaderboard, or Remove when every run is on it already (E25); only for runs with eval
 * scores, and once the org's pins are read.
 */
export function leaderboardAction(
	ws: Workspace,
	rows: readonly number[]
): (RunAction & { pinned: boolean }) | null {
	if (!rows.every((r) => evalScored(ws, r))) return null;
	const { entity, project } = ws.meta;
	const ids = rows.map((r) => ws.page.runs[r].id);
	const on = ids.map((id) => pins.has(entity, project, id));
	if (on.includes(null)) return null;
	const pinned = on.every(Boolean);
	const runs = rows
		.filter((_, i) => on[i] === pinned)
		.map((r) => ({ project, run: ws.page.runs[r].id, name: ws.nameOf(r) }));
	return {
		key: 'leaderboard',
		label: t(pinned ? 'runs.removeFromLeaderboard' : 'runs.addToLeaderboard'),
		pinned,
		icon: 'trophy',
		run: () => void pins.set(entity, runs, !pinned)
	};
}

/**
 * What can be done to `rows` (page rows), in one order everywhere (a row's menu and the run
 * page's): Compare when they are two runs, Edit and Compare with… for one run, then Tags, Add to group, Add to leaderboard, Move and Delete. `selection`: the rows are
 * the selection, which the dialogs read.
 */
export function runActions(
	ws: Workspace,
	rows: readonly number[],
	selection: boolean
): RunAction[] {
	const one = rows.length === 1;
	const open = (kind: 'edit' | 'move' | 'delete') => () =>
		selection ? ws.openDialog(kind) : ws.openDialog(kind, rows[0]);
	const out: RunAction[] = [];
	if (rows.length === 2) {
		const [a, b] = rows.map((r) => ws.page.runs[r].id);
		out.push({
			key: 'compare',
			label: t('runs.compare'),
			icon: 'git-compare-arrows',
			href: compareHref(
				ws.meta.entity,
				ws.meta.project,
				a,
				`${ws.meta.entity}/${ws.meta.project}/${b}`
			)
		});
	}
	if (one) {
		out.push({ key: 'edit', label: t('runs.editMore'), icon: 'pencil', run: open('edit') });
		// One run: Compare opens with it as A and B's list open.
		out.push({
			key: 'compare-with',
			label: t('runs.compareWith'),
			icon: 'git-compare-arrows',
			href: compareHref(ws.meta.entity, ws.meta.project, ws.page.runs[rows[0]].id)
		});
	}
	out.push(
		// Tags edit in a submenu beside the menu (TagsEditor), not a dialog.
		{ key: 'tag', label: t('common.tags'), icon: 'tag' },
		// The project's groups in a submenu, with New group… at its foot (RunMenuItems).
		{ key: 'group', label: t('runs.addToGroup'), icon: 'layers' },
		...[leaderboardAction(ws, rows)].filter((a) => a !== null),
		{ key: 'move', label: t('runs.moveToProject'), icon: 'folder-input', run: open('move') },
		{
			key: 'delete',
			label: t('runs.deleteMore', { n: rows.length }),
			icon: 'trash',
			run: open('delete'),
			destructive: true
		}
	);
	return out;
}
