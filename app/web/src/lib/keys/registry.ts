/**
 * Flock's places and shortcuts, declared once: the app layout builds the keymap from them, and
 * the palette's Go to rows, the `G` jumps, the nav hints and the `?` sheet all read that.
 */
import type { Keymap, Place, Shortcut } from '@cerulean-works/ui';
import { resolve } from '$app/paths';
import { datasetsHref } from '#lib/datasets.ts';
import { evalsHref } from '#lib/leaderboard.ts';
import { modelsHref } from '#lib/models.ts';
import { storageHref } from '#lib/storage.ts';
import { entityHref, orgHref } from '#lib/workspace/url.ts';

/** The places of the org in view; Datasets, Models and Storage only on a server with storage. */
export function places(org: string | null, s3: boolean): Place[] {
	const account: Place = {
		id: 'account',
		label: 'Account and keys',
		href: resolve('/(app)/account'),
		icon: 'user'
	};
	if (!org) return [account];
	return [
		{ id: 'home', label: 'Home', href: resolve('/(app)'), key: 'G H', icon: 'house' },
		{ id: 'runs', label: 'Runs', href: entityHref(org), key: 'G R', icon: 'activity' },
		{ id: 'evals', label: 'Evals', href: evalsHref(org), key: 'G E', icon: 'flask-conical' },
		...(s3
			? ([
					{
						id: 'datasets',
						label: 'Datasets',
						href: datasetsHref(org),
						key: 'G D',
						icon: 'database'
					},
					{ id: 'models', label: 'Models', href: modelsHref(org), key: 'G M', icon: 'box' },
					{
						id: 'storage',
						label: 'Storage',
						href: storageHref(org),
						key: 'G S',
						icon: 'hard-drive'
					}
				] satisfies Place[])
			: []),
		// Settings on Linear's key, so S is Storage's beside D and M.
		{ id: 'settings', label: 'Settings', href: orgHref(org), key: 'G ,', icon: 'settings' },
		account
	];
}

/**
 * Every shortcut, as the `?` sheet lists it. One without `run` here is given it by whoever
 * owns what it does (the layout its sidebar, the runs table its sort), registering it again
 * under the same id; the rest are keys a list or a page answers itself, only listed.
 */
export const SHORTCUTS: Shortcut[] = [
	// The keyboard layer's own two, named here so they lead the sheet.
	{ id: 'palette', label: 'Search and run commands', keys: '⌘ K' },
	{ id: 'shortcuts', label: 'Keyboard shortcuts', keys: '?' },
	{ id: 'sidebar', label: 'Hide or show the sidebar', keys: '[' },
	{ id: 'properties', label: 'Hide or show the properties', keys: ']' },
	{ id: 'list-search', label: 'Search', keys: '/', group: 'Lists' },
	{ id: 'list-next', label: 'Next row', keys: 'J', group: 'Lists' },
	{ id: 'list-previous', label: 'Previous row', keys: 'K', group: 'Lists' },
	{ id: 'list-open', label: 'Open the row', keys: '↵', group: 'Lists' },
	{ id: 'list-select', label: 'Select the row', keys: 'X', group: 'Lists' },
	{ id: 'list-extend', label: 'Select rows as you go', keys: '⇧ ↑ ⇧ ↓', group: 'Lists' },
	{ id: 'list-escape', label: 'Let go, or clear the selection', keys: 'Esc', group: 'Lists' },
	{ id: 'run-views', label: 'Table, Visualize, Charts', keys: 'T V C', group: 'Runs' },
	{
		id: 'run-layout',
		label: 'On Visualize: stacked or side by side',
		keys: 'V',
		group: 'Runs'
	},
	{ id: 'run-pick', label: 'Pick a run', keys: '↑ ↓', group: 'Runs' },
	{ id: 'run-tick', label: 'Tick the run', keys: '↵', group: 'Runs' },
	{ id: 'run-open', label: 'Open the run', keys: '→ O', group: 'Runs' },
	{ id: 'filter', label: 'Filter runs', keys: 'F', group: 'Runs' },
	{ id: 'sort', label: 'Sort runs', keys: '⇧ S', group: 'Runs' }
];

/** A shortcut declared above, with what its keys do. */
export function shortcut(id: string, run: Shortcut['run']): Shortcut {
	return { ...SHORTCUTS.find((s) => s.id === id)!, run };
}

/** A nav hint with the keys of its place or shortcut: `'Runs  G R'`. */
export function hintWithKeys(keymap: Keymap, text: string, id: string): string {
	const keys = keymap.lookup(id);
	return keys ? `${text}  ${keys}` : text;
}
