/**
 * What the app itself adds to the palette, on every page: the places (Datasets, Models and
 * Storage opening in place), the pages opened lately, the org's projects, the project's groups,
 * the run views, its dataset and model folders and buckets, pins and the theme.
 */
import type { CommandItem, IconName, Keymap, Level, PaletteController } from '@cerulean-works/ui';
import { page } from '$app/state';
import { groupHref, groupsHref, type GroupList } from '#lib/groups.ts';
import { mainMetric, pins } from '#lib/home/pins.svelte.ts';
import { pinnedAt, pinnedFirst, setPinned } from '#lib/project-pins.svelte.ts';
import { pathOf, recent, type Visit } from '#lib/recent.svelte.ts';
import { setTheme } from '#lib/theme.svelte.ts';
import type { Theme } from '#lib/theme.ts';
import type { ProjectInfo, RunDetail } from '#lib/types.ts';
import { projectHref } from '#lib/workspace/url.ts';
import { ORDER, pageRunViews } from './context.svelte.ts';
import { orgRunViews } from './filters.svelte.ts';
import {
	bucketItem,
	datasetFolder,
	datasetItem,
	datasetLevel,
	modelFolder,
	modelItem,
	modelLevel,
	projectLevel,
	runLevel,
	storageLevel
} from './levels.ts';
import { searchSummary } from './summary.ts';
import { orgData, warm } from './warm.svelte.ts';

const VISIT_ICONS: Record<Visit['kind'], IconName> = {
	run: 'activity',
	project: 'folder',
	group: 'layers',
	dataset: 'database',
	model: 'box',
	storage: 'hard-drive'
};

const THEMES: { theme: Theme; label: string; icon: IconName }[] = [
	{ theme: 'light', label: 'Light theme', icon: 'sun' },
	{ theme: 'dark', label: 'Dark theme', icon: 'moon' },
	{ theme: 'system', label: 'System theme', icon: 'monitor' }
];

/** The sections `/` narrows the palette to: what can be done here, not places to go. */
const ACTIONS = ['Selected', 'This page', 'Appearance'];

/** A recent page that opens in place too: a project (its groups and runs), a run (its tabs). */
function visitLevel(v: Visit): (() => Level) | undefined {
	const [, o, p, kind, id] = pathOf(v.href).split('/').map(decodeURIComponent);
	if (!o || !p) return undefined;
	if (v.kind === 'project' && !kind) return () => projectLevel(o, p);
	if (v.kind === 'run' && kind === 'runs' && id) return () => runLevel(o, p, id, v.label);
	return undefined;
}

/** The folder a dataset or model is in, shown beside its name. */
const folderOf = (path: string) =>
	path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : undefined;

/**
 * Adds the app's rows to a palette (the ⌘K dialog's, or Home's field's); the function returned
 * takes them away. Call it from an effect: it reads the org's lists once the palette shows.
 */
export function shellSources(palette: PaletteController, keymap: Keymap): () => void {
	const appearance = (): CommandItem[] =>
		THEMES.map(({ theme, label, icon }) => ({
			id: theme,
			label,
			group: 'Appearance',
			keywords: ['theme'],
			icon,
			run: () => setTheme(theme)
		}));
	const shell = () => page.data.shell;
	const org = (): string | null => {
		const s = shell();
		return s?.access === 'public' ? null : (s?.org ?? null);
	};
	const project = () => page.params.project ?? null;
	const groups = () => (page.data.groups as GroupList | null | undefined)?.groups ?? [];
	/** The org's lists, once read (warm.svelte.ts), while they are this org's. */
	const read = () => {
		const o = org();
		return o && shell()?.s3 && orgData.current?.org === o ? orgData.current : null;
	};

	// Read at idle once the app is up; again on showing, once they're old.
	$effect(() => {
		const o = org();
		if (palette.visible && o && shell()?.s3) warm(o);
	});

	/** Datasets, Models and Storage open in place too (Tab), listing what's at their top. */
	const inside = (id: string): (() => Level) | undefined => {
		const o = org();
		if (!o) return undefined;
		if (id === 'datasets') return () => ({ ...datasetLevel(o, ''), label: 'Datasets' });
		if (id === 'models') return () => ({ ...modelLevel(o, ''), label: 'Models' });
		if (id === 'storage') return () => storageLevel(o);
		return undefined;
	};

	const stops = [
		// The keymap's places, drawn here rather than by the controller: a library place has no
		// level to open in place.
		palette.source({
			id: 'places',
			order: ORDER.places,
			items: () =>
				keymap.places.map((p) => ({
					id: p.id,
					label: p.label,
					group: p.group ?? 'Go to',
					href: p.href,
					icon: p.icon,
					keywords: p.keywords,
					keys: keymap.lookup(p.id),
					level: inside(p.id)
				}))
		}),
		// Recent pages rank above an equal match elsewhere.
		palette.source({
			id: 'recent',
			order: ORDER.recent,
			boost: 1.25,
			items: () =>
				recent.all
					.filter(
						(v, i, all) =>
							pathOf(v.href) !== page.url.pathname &&
							all.findIndex((w) => pathOf(w.href) === pathOf(v.href)) === i
					)
					.slice(0, 5)
					.map((v) => ({
						id: pathOf(v.href),
						label: v.label,
						group: 'Recent',
						href: v.href,
						detail: v.detail,
						keywords: v.detail ? [v.detail] : [],
						icon: VISIT_ICONS[v.kind],
						level: visitLevel(v)
					}))
		}),
		palette.source({
			id: 'page',
			order: ORDER.page,
			items: () => {
				const o = org();
				const out: CommandItem[] = [];
				// On a run's page: pin one of its curves to Home (H10), its loss first.
				const run = page.data.run as RunDetail | undefined;
				if (o && run && run.entity === o) {
					const keys = (run.history_keys ?? []).filter((k) => !k.startsWith('_'));
					const first = mainMetric(keys);
					const ordered = first ? [first, ...keys.filter((k) => k !== first)] : keys;
					const label = run.display_name || run.id;
					if (ordered.length)
						out.push({
							id: 'pin-metric',
							label: 'Pin a metric to Home',
							group: 'This page',
							keywords: ['pin', 'plot', 'chart'],
							icon: 'pin',
							level: () => ({
								id: 'pin-metric',
								label: 'Pin',
								items: () =>
									ordered.map((metric) => {
										const pin = { org: o, project: run.project, run: run.id, label, metric };
										return {
											id: metric,
											label: metric,
											group: 'Metrics',
											detail: pins.has(pin) ? 'Pinned' : undefined,
											icon: 'pin',
											run: () => pins.add(pin)
										};
									})
							})
						});
				}
				// In a project: pin it to the top of the sidebar, or unpin it.
				const name = project();
				const info =
					o && name
						? shell()?.projects.find((p: ProjectInfo) => p.name === name && p.entity === o)
						: undefined;
				if (info) {
					const on = pinnedAt(info) != null;
					out.push({
						id: 'pin-project',
						label: on ? 'Unpin project' : 'Pin project',
						group: 'This page',
						keywords: ['star', 'favorite', 'sidebar'],
						icon: on ? 'star-off' : 'star',
						run: () => setPinned(info.entity, info.name, !on)
					});
				}
				return out;
			}
		}),
		palette.source({
			id: 'projects',
			order: ORDER.projects,
			items: () => {
				const o = org();
				if (!o) return [];
				return pinnedFirst((shell()?.projects ?? []) as ProjectInfo[]).map((p) => ({
					id: p.name,
					label: p.name,
					group: 'Projects',
					keywords: p.description ? [searchSummary(p.description)].filter(Boolean) : [],
					href: projectHref(o, p.name),
					// The sidebar's starred folder is not in the library's icon set: the star alone.
					icon: pinnedAt(p) != null ? 'star' : 'folder',
					level: () => projectLevel(o, p.name)
				}));
			}
		}),
		palette.source({
			id: 'groups',
			order: ORDER.groups,
			items: () => {
				const o = org();
				const name = project();
				const list = groups();
				if (!o || !name || !list.length) return [];
				return [
					{
						id: 'all',
						label: 'All groups',
						group: 'Groups',
						href: groupsHref(o, name),
						icon: 'layers'
					},
					...list.map((g): CommandItem => ({
						id: String(g.id),
						label: g.name,
						group: 'Groups',
						href: groupHref(o, name, g.id),
						color: g.color
					}))
				];
			}
		}),
		// A page with filters of its own (a project's runs) stands in for these with its own.
		palette.source({
			id: 'run-views',
			order: ORDER.runViews,
			items: () => {
				const o = org();
				return o && !pageRunViews.count ? orgRunViews(o) : [];
			}
		}),
		palette.source({
			id: 'storage',
			order: ORDER.storage,
			items: (query) => {
				const data = read();
				if (!data) return [];
				const o = data.org;
				const tops = data.tops;
				// Every dataset and model the walk found, only by typing: listed whole, they'd bury
				// everything else.
				const deep = query.trim() ? data.deep : null;
				return [
					...(tops?.datasets ?? []).map((path) => datasetFolder(o, path, 'Dataset folders')),
					...(tops?.models ?? []).map((path) => modelFolder(o, path, 'Model folders')),
					...(tops?.buckets ?? []).map((name) => bucketItem(o, name)),
					...(deep?.datasets ?? []).map((d) => ({
						...datasetItem(o, d.path, d.name, d.version),
						detail: folderOf(d.path)
					})),
					...(deep?.models ?? []).map((m) => ({
						...modelItem(o, m.name, m.primary),
						detail: folderOf(m.name)
					}))
				];
			}
		}),
		palette.source({ id: 'appearance', order: ORDER.appearance, items: appearance })
	];

	// `/` first, in the palette's empty field: only what can be done here. The palette has no
	// hook for a key of the app's, so the window hears it first.
	const onkeydown = (e: KeyboardEvent) => {
		if (e.key !== '/' || !palette.visible || palette.query || palette.level) return;
		const field = e.target instanceof HTMLInputElement && e.target.role === 'combobox';
		if (!field) return;
		e.preventDefault();
		// Home's field, just focused, lists its first section only: there the app's own actions.
		const rows = palette.peeking
			? appearance()
			: palette.sections
					.filter((s) => ACTIONS.includes(s.name))
					.flatMap((s) => s.rows.map((r) => r.item));
		palette.show({ id: 'actions', label: 'Actions', items: () => rows });
	};
	window.addEventListener('keydown', onkeydown, true);

	return () => {
		for (const stop of stops) stop();
		window.removeEventListener('keydown', onkeydown, true);
	};
}
