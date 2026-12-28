import { toast } from '@cerulean-works/ui';
import { loadColumns } from '#lib/data/page-reads.ts';
import { groupName } from '#lib/groups.ts';
import { t } from '#lib/i18n/index.ts';
import type { Workspace } from './workspace.svelte.ts';

/**
 * **New group…** from a runs menu: the form it opens outlives the menu, so what it acts on lives
 * here, and the table renders the form once (`NewGroupForm`).
 */
export const newGroup = $state<{
	open: boolean;
	/** The ⋯ (or the right-click's point) it opens from. */
	anchor: HTMLElement | null;
	ids: string[];
	/** The name offered: what varies among the runs (D225). */
	name: string;
}>({ open: false, anchor: null, ids: [], name: '' });

/** Opens the form for some page rows, from the menu open now. */
export async function openNewGroup(
	ws: Workspace,
	rows: readonly number[],
	anchor: HTMLElement | null,
	/** A name typed into a search that found no group: the form starts with it. */
	typed?: string
) {
	// The runs' config cells, as the group editor reads runs.
	const page = ws.page;
	let name = typed?.trim() ?? '';
	if (!name) {
		const indices = ws.meta.columns.flatMap((col, i) => (col.group === 'config' ? [i] : []));
		try {
			await loadColumns(fetch, { meta: ws.meta, page }, indices, ws.group);
		} catch (err) {
			if (page === ws.page && !(err instanceof DOMException && err.name === 'AbortError'))
				toast.error(t('groups.couldntReadConfigs'));
			return;
		}
		if (ws.page !== page) return;
		const keys = indices.map((i) => ws.meta.columns[i].key);
		const configs = rows.map((r) => Object.fromEntries(keys.map((k) => [k, ws.cell(r, k)])));
		const suggestion = groupName(configs, []);
		// Only use a setting as the name when it distinguishes the selected runs.
		if (!/ more$|created_at|command|^\d+ runs?$/.test(suggestion)) name = suggestion;
	}
	newGroup.ids = rows.map((r) => page.runs[r].id);
	newGroup.name = name;
	newGroup.anchor = anchor;
	newGroup.open = true;
}
