/**
 * Flock's places and shortcuts, declared once: the app layout builds the keymap from them, and
 * the palette's Go to rows, the `G` jumps, the nav hints and the `?` sheet all read that.
 */
import type { Place, Shortcut } from '@cerulean-works/ui';
import { resolve } from '$app/paths';
import { datasetsHref } from '#lib/datasets.ts';
import { t } from '#lib/i18n/index.ts';
import { evalsHref } from '#lib/leaderboard.ts';
import { modelsHref } from '#lib/models.ts';
import { storageHref } from '#lib/storage.ts';
import { entityHref, orgHref } from '#lib/workspace/url.ts';

/** The places of the org in view, found by their English names in every language. */
export function places(org: string | null): Place[] {
	const account: Place = {
		id: 'account',
		label: t('shell.accountAndKeys'),
		keywords: ['account', 'keys'],
		href: resolve('/(app)/account'),
		icon: 'user',
		// Reached from the switcher at the sidebar's foot, the palette and its key; not a row.
		nav: false
	};
	if (!org) return [account];
	return [
		{
			id: 'home',
			label: t('keys.home'),
			href: resolve('/(app)'),
			key: 'G H',
			icon: 'house',
			keywords: ['home']
		},
		// Exact: a project's pages sit under the org's address but are the project's, not Runs'.
		{
			id: 'runs',
			label: t('common.runs'),
			href: entityHref(org),
			key: 'G R',
			icon: 'activity',
			exact: true
		},
		{
			id: 'evals',
			label: t('common.evals'),
			href: evalsHref(org),
			key: 'G E',
			icon: 'flask-conical',
			keywords: ['evals']
		},
		{
			id: 'datasets',
			label: t('common.datasets'),
			href: datasetsHref(org),
			key: 'G D',
			icon: 'database',
			keywords: ['datasets']
		},
		{
			id: 'models',
			label: t('common.models'),
			href: modelsHref(org),
			key: 'G M',
			icon: 'box',
			keywords: ['models']
		},
		{
			id: 'storage',
			label: t('common.storage'),
			href: storageHref(org),
			key: 'G S',
			icon: 'hard-drive',
			keywords: ['storage']
		},
		// Settings on Linear's key, so S is Storage's beside D and M.
		{
			id: 'settings',
			label: t('common.settings'),
			keywords: ['settings'],
			href: orgHref(org),
			key: 'G ,',
			icon: 'settings',
			nav: false
		},
		account
	];
}

/**
 * Every shortcut, as the `?` sheet lists it. One without `run` here is given it by whoever
 * owns what it does (the runs table its sort), registering it again
 * under the same id; the rest are keys a list or a page answers itself, only listed.
 */
export const shortcuts = (): Shortcut[] => [
	// The keyboard layer's own two, named here so they lead the sheet.
	{ id: 'palette', label: t('keys.palette'), keys: '⌘ K' },
	{ id: 'shortcuts', label: t('keys.shortcuts'), keys: '?' },
	{ id: 'properties', label: t('keys.properties'), keys: ']' },
	{ id: 'comments', label: t('comments.title'), keys: '⇧ C' },
	{ id: 'run-views', label: t('keys.runViews'), keys: 'T V C', group: t('common.runs') },
	{
		id: 'run-layout',
		label: t('keys.runLayout'),
		keys: 'V',
		group: t('common.runs')
	},
	{ id: 'run-pick', label: t('keys.runPick'), keys: '↑ ↓', group: t('common.runs') },
	{ id: 'run-tick', label: t('keys.runTick'), keys: '↵', group: t('common.runs') },
	{ id: 'run-open', label: t('keys.runOpen'), keys: '→ O', group: t('common.runs') },
	{ id: 'filter', label: t('keys.filter'), keys: 'F', group: t('common.runs') },
	{ id: 'sort', label: t('keys.sort'), keys: '⇧ S', group: t('common.runs') }
];

/** A shortcut declared above, with what its keys do. */
export function shortcut(id: string, run: Shortcut['run']): Shortcut {
	return { ...shortcuts().find((s) => s.id === id)!, run };
}
