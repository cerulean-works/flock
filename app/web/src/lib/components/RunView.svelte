<script lang="ts" module>
	/**
	 * Visualize's layout as the viewer last left it in this tab, shared across pages: the
	 * layout's data (from the cookies) is read once per visit, so a change made on one page would
	 * otherwise be undone on the next.
	 */
	const layout = $state<{ stacked: boolean | null; tableH: number | null }>({
		stacked: null,
		tableH: null
	});
</script>

<script lang="ts">
	import {
		Button,
		Chip,
		EmptyState,
		Icon,
		PageHeader,
		Pager,
		Tabs,
		hint
	} from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { untrack, type ComponentProps, type Snippet } from 'svelte';
	import { goto, refreshAll } from '$app/navigation';
	import { page } from '$app/state';
	import { runValues } from '#lib/data/run-values.svelte.ts';
	import type { GroupList } from '#lib/groups.ts';
	import { openNewGroup } from '#lib/workspace/new-group.svelte.ts';
	import { leaderboardAction, runActions } from '#lib/workspace/run-actions.ts';
	import { addToGroup, changeTags, deleteTag } from '#lib/workspace/run-edits.ts';
	import type { ResolvedPathname } from '$app/types';
	import { clearRunPages, shareProjectView } from '#lib/data/cache.ts';
	import { LiveConnection, type ProjectEvent } from '#lib/data/live.ts';
	import { releasePageReads } from '#lib/data/page-reads.ts';
	import { EvalsView } from '#lib/evals-view.svelte.ts';
	import type { Crumb } from '#lib/storage.ts';
	import { trailTo } from '#lib/trail.ts';
	import { clampWidth, NAME_W, saveWidth, STACKED_COOKIE, TABLE_H, TABLE_W } from '#lib/widths.ts';
	import {
		chipParts,
		chipSegments,
		describeFilters,
		dropChip,
		flipJoiner,
		joinSegments,
		type RunFilter
	} from '#lib/workspace/filters.ts';
	import { columnLabel } from '#lib/workspace/columns.ts';
	import { applyRunQuery, PAGE_SIZES, rememberSize, runHref } from '#lib/workspace/url.ts';
	import { ORDER, pageKeymap, pagePalette } from '#lib/palette/context.svelte.ts';
	import {
		compareSource,
		pickSource,
		runsSource,
		selectionCommands,
		viewSource,
		type PaletteRun
	} from '#lib/palette/runs.svelte.ts';
	import {
		isProjectView,
		rememberView,
		type ProjectView
	} from '#lib/workspace/project-view.svelte.ts';
	import { getWorkspace } from '#lib/workspace/workspace.svelte.ts';
	import { MediaQuery } from 'svelte/reactivity';
	import ViewSettings, { type DisplaySetting } from './ViewSettings.svelte';
	import { PAGER_PILL } from './InlinePager.svelte';
	import CommentsButton from './comments/CommentsButton.svelte';
	import DeleteRunsDialog from './DeleteRunsDialog.svelte';
	import EditRunDialog from './EditRunDialog.svelte';
	import EvalsTable from './EvalsTable.svelte';
	import MoveRunsDialog from './MoveRunsDialog.svelte';
	import ResizeHandle from './ResizeHandle.svelte';
	import RunFilters from './RunFilters.svelte';
	import RunSearch from './RunSearch.svelte';
	import RunsTable from './RunsTable.svelte';

	/**
	 * A page of runs with the Runs page's tools: the table, the charts, or both side by side,
	 * with search, filters, columns, plot settings, full-screen panels and the run dialogs. The
	 * Runs page shows the project's runs in it, and a group's page its members (026): the page
	 * makes the workspace (`setWorkspace`) with where its runs come from, and gives the header.
	 */
	interface Props {
		prepareCatalog?: () => Promise<import('#lib/types.ts').WorkspaceData>;
		chartUI?: typeof import('./chart-view.ts') | null;
		title: string;
		/** The header's steps between the project and the title (see `trailTo`). */
		trail?: Crumb[];
		/** Beside the title, before its badges: a group's swatch. */
		leading?: Snippet;
		badges?: Snippet;
		/** At the right of the title row (the live status). */
		actions?: Snippet;
		/** The charts' own controls, at the toolbar's right end while they show (a group's Display). */
		chartTools?: Snippet;
		/** At the toolbar's right end, before the charts' own controls. */
		trailing?: Snippet;
		/** The view a URL that names none opens in. */
		initialView: ProjectView;
		/** Whether a view picked here is the one the next project opens in (the Runs page). */
		remember?: boolean;
		/** The table's suggested columns (see RunsTable). */
		primary?: readonly string[] | null;
		/** The suggested columns were dragged into a new order (see RunsTable). */
		onprimaryorder?: (keys: string[]) => void;
		/** Shown in place of the runs when there are none, unless a search or filter hides them. */
		empty: Snippet;
		/** The project was renamed, deleted or made private (see LiveConnection). */
		onproject: (e: ProjectEvent) => void;
		/** The width of the name column, and of the table beside the charts, as last dragged. */
		nameW: number;
		tableW: number;
		/** Visualize with the table above the charts, as the viewer last left it (a cookie). */
		stacked?: boolean;
		/** The table's height above the charts, stacked. */
		tableH?: number;
		/** Outside the org: read-only, with no run actions (D116). */
		readonly: boolean;
		/** Whether the table offers its Evals preset (the Runs page). */
		evalPreset?: boolean;
		/** Whether the preset is on until the viewer turns it off (a group of eval runs). */
		evalsFirst?: boolean;
		/** Best by on the table's headers (a group's page; see RunsTable). */
		best?: ComponentProps<typeof RunsTable>['best'];
		/** How the runs are drawn (a group's Group by, Color by, …), atop the view's settings. */
		display?: DisplaySetting[];
	}

	let {
		prepareCatalog,
		chartUI,
		title,
		trail,
		leading,
		badges,
		actions,
		chartTools,
		trailing,
		initialView,
		remember = false,
		primary = null,
		onprimaryorder,
		empty,
		onproject,
		nameW: savedNameW,
		tableW: savedTableW,
		stacked: savedStacked = false,
		tableH: savedTableH = TABLE_H.initial,
		readonly,
		evalPreset = false,
		evalsFirst = false,
		best = null,
		display = []
	}: Props = $props();

	const ws = getWorkspace();
	const livePage = $derived(ws.page);
	const liveMeta = $derived(ws.meta);

	function revalidate() {
		clearRunPages();
		void refreshAll();
	}
	const live = new LiveConnection(ws, (e) => onproject(e), revalidate);
	$effect(() => {
		if (!remember) return;
		const resume = () => {
			if (document.visibilityState === 'visible') revalidate();
		};
		const restored = (event: PageTransitionEvent) => {
			if (event.persisted) revalidate();
		};
		document.addEventListener('visibilitychange', resume);
		window.addEventListener('pageshow', restored);
		return () => {
			document.removeEventListener('visibilitychange', resume);
			window.removeEventListener('pageshow', restored);
		};
	});
	$effect(() => {
		const current = livePage;
		return () => releasePageReads(current);
	});
	$effect(() => {
		const current = livePage;
		const meta = liveMeta;
		const charts = current.layout ? current.layout === 'charts' : chartsShown || fullscreen != null;
		untrack(() => live.connect(meta, current, charts));
		return () => live.close();
	});

	// Runs created or removed elsewhere, and metrics first logged, shift the page: it is read
	// again by itself, at most once every `RELOAD_MS` however many arrive, and not while the
	// viewer is in the middle of something it would disturb (that waits until it ends).
	const RELOAD_MS = 2000;
	const stale = $derived(ws.newRuns > 0 || ws.removedRuns > 0 || ws.newMetrics > 0);

	const OPEN_LAYER =
		'[data-slot="popover-content"], [data-slot="dropdown-menu-content"], [data-slot="select-content"]';

	/** A drag, a selection in the table, or an open dialog or menu. */
	const busy = () =>
		ws.dragging ||
		ws.selected.size > 0 ||
		ws.dialog != null ||
		ws.editing != null ||
		ws.unpinAsk != null ||
		!!document.querySelector(OPEN_LAYER);

	$effect(() => {
		if (!stale) return;
		let timer = setTimeout(function reload() {
			if (busy()) {
				timer = setTimeout(reload, RELOAD_MS);
				return;
			}
			// Counted again from the page read now (see LiveConnection).
			ws.newRuns = ws.removedRuns = ws.newMetrics = 0;
			clearRunPages();
			void refreshAll();
		}, RELOAD_MS);
		return () => clearTimeout(timer);
	});

	/** The runs' name column, beside the table's columns or the charts; the viewer can drag it. */
	let nameW = $derived(savedNameW);
	/** The table beside the charts (Visualize): always wider than its names. */
	let tableW = $derived(savedTableW || TABLE_W.initial);
	const shownTableW = $derived(Math.max(tableW, nameW + 160));
	/** Visualize stacked: the table above the charts. A second click on Visualize flips it. */
	const stacked = $derived(layout.stacked ?? savedStacked);
	function flipStacked() {
		layout.stacked = !stacked;
		const age = layout.stacked ? 31536000 : 0;
		document.cookie = `${STACKED_COOKIE}=1; path=/; max-age=${age}; samesite=lax`;
	}
	/**
	 * Whether Visualize was already on when its tab was pressed, so a click flips only then; and
	 * whether a key flipped it, so the click a key may also send doesn't flip it back.
	 */
	let visualizeOn = false;
	let flippedByKey = false;
	function onvisualizeclick(e: MouseEvent) {
		// A click with no press before it (`detail` 0: a key or assistive technology).
		const on = e.detail === 0 ? !flippedByKey && view === 'visualize' : visualizeOn;
		if (on) flipStacked();
		visualizeOn = flippedByKey = false;
	}
	/** The workspace's height; stacked, the table leaves the charts at least `CHARTS_MIN`. */
	let mainH = $state(0);
	const CHARTS_MIN = 200;
	const tableHMax = $derived(
		Math.min(TABLE_H.max, Math.max(TABLE_H.min, mainH ? mainH - CHARTS_MIN : TABLE_H.max))
	);
	const tableH = $derived(layout.tableH ?? savedTableH);
	/** The same limit in CSS, so the first paint, before the height is known, keeps it too. */
	const tableHCss = $derived(`min(${tableH}px, max(${TABLE_H.min}px, 100% - ${CHARTS_MIN}px))`);

	// URL is the source of truth for view and full-screen panel, so both survive reloads and
	// are server-rendered. The route loads a matching snapshot when the view changes.
	// Optimistic overrides make the switch land on the same frame as the click.
	let viewOverride = $state<ProjectView | null>(null);
	let panelOverride = $state<number | null | undefined>(undefined);

	/** The view whose URL names none: the table on the Runs page, else the one it opens in. */
	const plainView = $derived<ProjectView>(remember ? 'table' : initialView);

	const urlView = $derived.by((): ProjectView => {
		const v = page.url.searchParams.get('view');
		if (isProjectView(v)) return v;
		// A link to the Evals preset opens on the table it is a preset of.
		return evalPreset && page.url.searchParams.get('preset') === 'evals' ? 'table' : initialView;
	});
	const urlPanel = $derived.by(() => {
		const id = page.url.searchParams.get('panel');
		if (!id) return null;
		const i = ws.findPanel(id);
		return i === -1 ? null : i;
	});
	const view = $derived(viewOverride ?? urlView);
	// The Evals preset of the table: its eval runs by suites, ranked. Offered once a run has a
	// suite score (`flock eval log` writes `suites/<suite>`).
	const hasEvals = $derived(
		evalPreset && ws.meta.columns.some((c) => c.key.startsWith('summary.suites/'))
	);
	const preset = $derived(page.url.searchParams.get('preset'));
	const evals = $derived(hasEvals && (preset === 'evals' || (evalsFirst && preset === null)));
	/** The Evals table shows in place of the runs table (the table view only). */
	const evalsShown = $derived(evals && view === 'table');
	const evalsView = new EvalsView(ws);
	let evalsTable = $state<EvalsTable>();
	const fullscreen = $derived(panelOverride !== undefined ? panelOverride : urlPanel);

	function hrefWith(changes: Record<string, string | null>): ResolvedPathname {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- built for a link, never rendered
		const params = new URLSearchParams(page.url.search);
		for (const [k, v] of Object.entries(changes)) {
			if (v == null) params.delete(k);
			else params.set(k, v);
		}
		return ws.href(params);
	}

	/** A page of runs: the same query at another page or size. */
	function pageHref(changes: { page: number; size?: number }): ResolvedPathname {
		const params = new URLSearchParams(page.url.search);
		applyRunQuery(params, { ...ws.page.query, ...changes });
		return ws.href(params);
	}
	/** A new page size keeps the first run shown on screen; every project opens at it from now on. */
	function resize(size: number) {
		const first = (ws.page.query.page - 1) * ws.meta.pageSize;
		rememberSize(size);
		void goto(pageHref({ size, page: Math.floor(first / size) + 1 }), { reset: false });
	}

	const viewHref = (v: ProjectView) => hrefWith({ view: v === plainView ? null : v });
	/** A panel full screen, over the charts: from the table, over the charts alone. */
	const panelHref = (p: number) => {
		const under = view === 'table' ? 'charts' : view;
		return hrefWith({ panel: ws.panelDefs[p].id, view: under === plainView ? null : under });
	};

	function setView(v: ProjectView, e?: MouseEvent) {
		e?.preventDefault();
		if (v === view) return;
		viewOverride = v;
		if (remember) rememberView(v);
		ws.cursor = null;
		const href = viewHref(v);
		const catalog =
			!evals &&
			prepareCatalog &&
			(ws.page.layout === 'charts'
				? Promise.resolve({ meta: ws.meta, page: ws.page })
				: v !== 'table'
					? prepareCatalog()
					: undefined);
		const release = catalog ? shareProjectView(href, catalog) : undefined;
		void goto(href, { replace: true, reset: false }).finally(() => {
			release?.();
			if (viewOverride === v) viewOverride = null;
		});
	}

	/** Set when this tab opened the panel, so closing can pop history instead of pushing. */
	let openedHere = false;

	function openPanel(m: number, e?: MouseEvent) {
		if (e && (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0)) return;
		e?.preventDefault();
		panelOverride = m;
		ws.cursor = null;
		const replace = fullscreen != null;
		if (!replace) openedHere = true;
		void goto(panelHref(m), { replace, reset: false }).finally(() => (panelOverride = undefined));
	}

	function closePanel(e?: MouseEvent) {
		e?.preventDefault();
		panelOverride = null;
		ws.cursor = null;
		ws.hover = null;
		if (openedHere) {
			openedHere = false;
			history.back();
			// popstate updates page.url; drop the override once it has.
			setTimeout(() => (panelOverride = undefined), 0);
		} else {
			void goto(hrefWith({ panel: null }), { replace: true, reset: false }).finally(
				() => (panelOverride = undefined)
			);
		}
	}

	const neighbours = $derived.by(() => {
		if (fullscreen == null) return { prev: null, next: null };
		const flat = ws.sections.flatMap((s) => s.panels);
		const i = flat.indexOf(fullscreen);
		return { prev: i > 0 ? flat[i - 1] : null, next: i < flat.length - 1 ? flat[i + 1] : null };
	});

	const KEYS: Record<string, ProjectView> = { t: 'table', v: 'visualize', c: 'charts' };

	function onkeydown(e: KeyboardEvent) {
		const t = e.target as HTMLElement;
		if (
			t.closest('input, textarea, select, [contenteditable]') ||
			e.metaKey ||
			e.ctrlKey ||
			e.altKey
		)
			return;
		// Open menus, popovers and the full-screen dialog handle their own keys (Escape included).
		if (t.closest('[role="menu"], [role="listbox"], [role="slider"], [role="tablist"]')) return;
		if (document.querySelector(OPEN_LAYER) || ws.editing != null) return;
		if (e.key === 'Escape') {
			if (fullscreen == null && view !== 'charts' && ws.selected.size) ws.selected.clear();
			else if (fullscreen == null) ws.pinnedId = null;
		} else if (fullscreen != null && e.key === 'ArrowLeft' && neighbours.prev != null) {
			openPanel(neighbours.prev);
		} else if (fullscreen != null && e.key === 'ArrowRight' && neighbours.next != null) {
			openPanel(neighbours.next);
		} else if (fullscreen == null && KEYS[e.key]) {
			// V on Visualize flips it between side by side and stacked, as a second click does.
			if (KEYS[e.key] === 'visualize' && view === 'visualize') flipStacked();
			else setView(KEYS[e.key]);
		} else if (fullscreen == null && e.key === 'f' && filterControl && !page.data.shell?.me) {
			// Signed out there's no palette, whose keymap opens it inside Filter on F (and inside
			// Sort on Shift+S): the filter menu instead.
			e.preventDefault();
			filterControl.pick();
		}
	}

	// What this page offers the palette (Cmd+K): its views, its filter and its runs.
	const palette = pagePalette();
	const keymap = pageKeymap();
	/** The ticked runs' dialogs that have keys, in the `?` sheet's words. */
	const RUN_KEYS = {
		edit: { label: t('runs.keyEdit'), keys: 'E' },
		move: { label: t('runs.keyMove'), keys: 'M' },
		delete: { label: t('runs.keyDelete'), keys: '⌘ ⌫' }
	};
	$effect(() =>
		palette.source(
			viewSource([
				{ label: t('runs.viewTable'), key: 't', set: () => setView('table'), on: view === 'table' },
				{
					label: t('runs.viewVisualize'),
					key: 'v',
					set: () => setView('visualize'),
					on: view === 'visualize',
					// Its two layouts, as a second click on its tab flips them.
					layouts: [false, true].map((stack) => ({
						label: t(stack ? 'runs.layoutStacked' : 'runs.layoutSideBySide'),
						stacked: stack,
						on: view === 'visualize' && stacked === stack,
						set: () => {
							setView('visualize');
							if (stacked !== stack) flipStacked();
						}
					}))
				},
				{ label: t('common.charts'), key: 'c', set: () => setView('charts'), on: view === 'charts' }
			])
		)
	);
	/** A page row as the palette compares it. */
	const paletteRun = (row: number): PaletteRun => ({
		entity: ws.meta.entity,
		project: ws.meta.project,
		id: ws.page.runs[row].id,
		label: ws.nameOf(row),
		job: (ws.cell(row, 'job_type') as string | null | undefined) ?? null
	});
	// The selection, for the palette: tag it, add it to a group, compare two runs.
	$effect(() => {
		const ids = [...ws.selected];
		if (!ids.length) return;
		const rows = ws.rowsOf(ids);
		const { entity, project } = ws.meta;
		const what = ids.length === 1 ? ws.nameOf(rows[0]) : t('runs.nRuns', { n: ids.length });
		return selectionCommands(palette, {
			count: ids.length,
			tags: () => {
				const on: Record<string, number> = {};
				for (const r of ws.rowsOf(ids)) {
					const list = ws.cell(r, 'tags');
					if (Array.isArray(list)) for (const t of list) on[t] = (on[t] ?? 0) + 1;
				}
				const known = runValues(entity, project, ['tags'], ws.group).tags ?? [];
				const all = new Set([...known.map((v) => String(v.value)), ...Object.keys(on)]);
				return [...all].sort().map((tag) => ({
					tag,
					on: on[tag] ?? 0,
					runs: known.find((v) => String(v.value) === tag)?.runs ?? on[tag] ?? 0
				}));
			},
			tag: (tag, on) => void changeTags(ids, on ? { add: tag } : { remove: tag }),
			deleteTag: (tag) => void deleteTag(entity, project, tag),
			groups: () =>
				(page.data.groups as GroupList | null | undefined)?.groups?.map((g) => ({
					id: g.id,
					name: g.name,
					color: g.color
				})) ?? null,
			addToGroup: (id) => {
				const g = (page.data.groups as GroupList | null | undefined)?.groups?.find(
					(x) => x.id === id
				);
				if (g) void addToGroup(entity, project, ids, g, what);
			},
			newGroup: (name) => openNewGroup(ws, rows, null, name),
			pair: runActions(ws, rows, true).some((a) => a.key === 'compare')
				? { a: paletteRun(rows[0]), b: paletteRun(rows[1]) }
				: null,
			leaderboard: ((board) => (board ? { pinned: board.pinned, run: () => board.run?.() } : null))(
				leaderboardAction(ws, rows)
			),
			actions: runActions(ws, rows, true).flatMap((a) =>
				a.run && a.key in RUN_KEYS
					? [
							{
								id: a.key,
								label: a.label,
								icon: a.icon,
								shortcut: `run-${a.key}`,
								run: a.run,
								danger: a.destructive
							}
						]
					: []
			)
		});
	});
	// The same, as keys on the runs ticked: E edits one, M moves, ⌘⌫ deletes.
	$effect(() =>
		keymap.register({
			shortcuts: Object.entries(RUN_KEYS).map(([kind, { label, keys }]) => ({
				id: `run-${kind}`,
				label,
				keys,
				group: t('common.runs'),
				when: () => (kind === 'edit' ? ws.selected.size === 1 : ws.selected.size > 0),
				run: () => ws.openDialog(kind as keyof typeof RUN_KEYS)
			}))
		})
	);
	// The page's runs, to tick in the palette (Tag runs…, Add runs to group…): the table's selection.
	$effect(() =>
		palette.source(
			pickSource({
				runs: () =>
					ws.page.runs.map((r, i) => ({
						id: r.id,
						label: ws.nameOf(i),
						state: String(ws.cell(i, 'state') ?? ''),
						on: ws.selected.has(r.id)
					})),
				toggle: (id) => {
					if (ws.selected.has(id)) ws.selected.delete(id);
					else ws.selected.add(id);
				}
			})
		)
	);
	// The palette offers to compare two runs (choosing A, B and, for two evals, the benchmark).
	$effect(() =>
		palette.source(compareSource({ entity: ws.meta.entity, project: ws.meta.project }))
	);
	$effect(() => {
		const { entity, project } = ws.meta;
		return palette.source(
			runsSource(() =>
				ws.page.runs.map((r, i) => ({
					label: ws.nameOf(i),
					href: runHref(entity, project, r.id),
					project
				}))
			)
		);
	});

	let table = $state<RunsTable>();

	/** The runs shown are a search's or a filter's, not all of the page's. */
	let more = $state(false);
	let filterControl = $state<{ edit: () => void; pick: () => void } | null>(null);
	const kindOf = (key: string) => ws.meta.columns.find((c) => c.key === key)?.kind;
	/** A column as its header names it, for the chips. */
	const labelOf = (key: string) => {
		const col = ws.meta.columns.find((c) => c.key === key);
		return col ? columnLabel(col) : key;
	};
	const me = $derived(page.data.shell?.me?.id as number | undefined);

	/** The search dropped, from the first page (its chip on a phone, where the field hides). */
	function dropSearch() {
		const params = new URLSearchParams(page.url.search);
		applyRunQuery(params, { ...ws.page.query, search: '', page: 1 });
		ws.selected.clear();
		void goto(ws.href(params), { reset: false });
	}

	/** The filters as chips, in segments: chips in one join with or, segments with and. */
	const segments = $derived(chipSegments(ws.page.query.filters));
	/** Each segment's first chip's place in the row, so joiners and crosses name a chip. */
	const starts = $derived(
		segments.reduce<number[]>((at, _, i) => [...at, i ? at[i - 1] + segments[i - 1].length : 0], [])
	);

	/** The run query with other filters, from the first page. */
	function setFilters(filters: RunFilter[]) {
		const params = new URLSearchParams(page.url.search);
		applyRunQuery(params, { ...ws.page.query, filters, page: 1 });
		ws.selected.clear();
		void goto(ws.href(params), { reset: false });
	}

	/** The row without chip `k`, the rest joined as before. */
	const dropFilter = (k: number) => setFilters(joinSegments(dropChip(segments, k)));

	/** The joiner after chip `k` the other way: and joins its neighbours with or; or splits. */
	const flipAfter = (k: number) => setFilters(joinSegments(flipJoiner(segments, k)));

	const narrowed = $derived(!!ws.page.query.search || ws.page.query.filters.length > 0);

	const noMatch = $derived.by(() => {
		const { search, filters } = ws.page.query;
		if (!filters.length) return t('runs.noneNamed', { search });
		const where = describeFilters(filters, kindOf, false, ws.people);
		if (!search) return t('runs.noneWhere', { where });
		return t('runs.noneNamedWhere', { search, where });
	});

	const tableShown = $derived(view !== 'charts');
	const chartsShown = $derived(view !== 'table');
	// Add panel in ⌘K too, wherever its + shows.
	$effect(() => {
		// As the bar's +: not on a project with no runs to plot.
		if (!chartsShown || !(ws.page.total > 0 || narrowed)) return;
		return palette.source({
			id: 'add-panel',
			order: ORDER.page,
			items: () => [
				{
					id: 'add-panel',
					label: t('runs.addPanelMore'),
					group: t('palette.thisPage'),
					keywords: ['chart', 'plot', 'new'],
					icon: 'plus',
					run: () => ws.newPanel()
				}
			]
		});
	});
	/** Where the charts start: past the names, or past the table beside them. */
	/** A phone: Visualize always stacks, and Charts takes the whole width, without the names. */
	const phone = new MediaQuery('(max-width: 639px)');
	const prepareCharts = $derived(remember && ws.page.layout === 'charts' && !evalsShown);
	const predictVisualize = $derived(prepareCharts && view === 'table');
	const below = $derived(view === 'visualize' && (stacked || phone.current));
	const paneLeft = $derived(
		below || (predictVisualize && (stacked || phone.current))
			? 0
			: view === 'visualize' || predictVisualize
				? shownTableW
				: phone.current
					? 0
					: nameW
	);
	/** The phone's row of controls under the bar, whose room the page below makes. */
	let moreH = $state(0);
</script>

<svelte:window {onkeydown} />

{#snippet marks()}
	{@render leading?.()}
	{@render badges?.()}
{/snippet}

<div
	class="flex min-h-0 flex-1 flex-col"
	data-sveltekit-reset={false}
	style="--name-w: {nameW}px; --table-w: {shownTableW}px; --table-h: {tableHCss}; --pane-left: {paneLeft}px"
>
	<PageHeader
		{title}
		breadcrumbs={trailTo(title, { steps: trail })}
		badges={leading || badges ? marks : undefined}
		{actions}
	>
		{#snippet toolbar()}
			<Tabs.Root value={view} onValueChange={(v) => setView(v as ProjectView)}>
				<!-- No counts, so the toggle keeps its width from page to page. -->
				<Tabs.List aria-label={t('common.view')}>
					<Tabs.Trigger value="table" {@attach hint(t('runs.hintTable'))}
						>{t('runs.viewTable')}</Tabs.Trigger
					>
					<!-- Clicked again while on, it flips the table and charts between side by side and
					     stacked; its icon shows which. -->
					<Tabs.Trigger
						value="visualize"
						onpointerdown={() => (visualizeOn = view === 'visualize')}
						onclick={onvisualizeclick}
						onkeydown={(e) => {
							if ((e.key === 'Enter' || e.key === ' ') && view === 'visualize') {
								flipStacked();
								// Only for this activation: the click a key may send comes at once.
								flippedByKey = true;
								setTimeout(() => (flippedByKey = false));
							}
						}}
						{@attach hint(t(stacked ? 'runs.hintStacked' : 'runs.hintSideBySide'))}
					>
						<!-- The layout mark only while Visualize is open, where a second click flips it. -->
						{#if view === 'visualize'}
							{#if stacked}<Icon name="rows-2" />{:else}<Icon name="columns-2" />{/if}
						{/if}
						{t('runs.viewVisualize')}
					</Tabs.Trigger>
					<Tabs.Trigger value="charts" {@attach hint(t('runs.hintCharts'))}
						>{t('common.charts')}</Tabs.Trigger
					>
				</Tabs.List>
			</Tabs.Root>
			<span class="flex-1"></span>

			<!-- Before the icons: its words change width (Show / Hide), so the icons stay put. -->
			{#if evalsShown && evalsView.others}
				{@const others = t(evalsView.showOther ? 'runs.hideOthers' : 'runs.showOthers', {
					n: evalsView.others
				})}
				<Button
					variant="quiet"
					size="bar"
					aria-label={others}
					onclick={() => (evalsView.showOther = !evalsView.showOther)}
				>
					<!-- Short on a phone, where the tabs need the room. -->
					<span class="max-sm:hidden">{others}</span>
					<span class="sm:hidden"
						>{evalsView.showOther ? '−' : '+'}{t('runs.othersShort', { n: evalsView.others })}</span
					>
				</Button>
			{/if}
			{#if ws.page.total > 0 || narrowed}
				<!-- On a phone the controls fold behind one button and open as a row under the bar. -->
				<Button
					variant={more ? 'quiet-on' : 'quiet'}
					size="icon-bar"
					class="sm:hidden"
					aria-label={t('runs.moreControls')}
					aria-expanded={more}
					onclick={() => (more = !more)}
					icon="ellipsis"
				/>
				<div
					bind:clientHeight={moreH}
					class={[
						'flex items-center gap-1',
						more
							? 'max-sm:absolute max-sm:inset-x-0 max-sm:top-full max-sm:z-20 max-sm:flex-wrap max-sm:border-b max-sm:border-divider max-sm:bg-background max-sm:px-3 max-sm:py-1.5'
							: 'max-sm:hidden'
					]}
				>
					<!-- With no runs yet, only the view tabs: nothing here could act. Add panel first,
					     so the icons after it stay put between Table and the views with charts. -->
					{#if chartsShown}
						<Button
							variant="quiet"
							size="icon-bar"
							aria-label={t('runs.addPanel')}
							{@attach hint(t('runs.addPanel'))}
							onclick={() => ws.newPanel()}
							icon="plus"
						/>
					{/if}
					<RunSearch />
					<RunFilters bind:this={filterControl} />

					{#if tableShown && hasEvals && view === 'table'}
						<Button
							variant={evals ? 'quiet-on' : 'quiet'}
							size="icon-bar"
							aria-pressed={evals}
							aria-label={t('common.evals')}
							href={hrefWith(
								evals
									? { preset: evalsFirst ? 'off' : null, view: 'table' }
									: { preset: evalsFirst ? null : 'evals' }
							)}
							data-sveltekit-replacestate
							{@attach hint(t('runs.evalsHint'))}
							icon="clipboard-check"
						/>
					{/if}
					<ViewSettings
						columns={!tableShown
							? null
							: evalsShown
								? { keys: evalsView.keys, onjump: (key) => evalsTable?.scrollToColumn(key) }
								: { onjump: (key) => table?.scrollToColumn(key) }}
						charts={chartsShown}
						{display}
					/>
				</div>
			{/if}
			<CommentsButton />
			{@render trailing?.()}
			{#if chartsShown && chartTools}
				{@render chartTools()}
			{/if}
		{/snippet}
	</PageHeader>
	{#if more && phone.current}
		<!-- Room for the phone's row of controls, so it covers nothing. -->
		<div class="flex-none" style:height="{moreH}px" aria-hidden="true"></div>
	{/if}
	{#if ws.page.query.filters.length || (phone.current && ws.page.query.search)}
		<!-- The filters in effect, one chip each: a click edits them, the cross drops one. On a
		     phone, where the search field folds away, the search too. -->
		<div
			class="flex min-h-9 flex-none flex-wrap items-center gap-1.5 border-b border-divider py-1 pr-4 pl-5"
			aria-label={t('filters.filters')}
			role="group"
		>
			{#if phone.current && ws.page.query.search}
				<Chip
					label={t('runs.nameContains', { text: ws.page.query.search })}
					class="max-w-80"
					onremove={dropSearch}
				/>
			{/if}
			{#each segments as segment, si (si)}
				{#if si > 0}
					{@render joiner(starts[si] - 1, 'and')}
				{/if}
				<!-- An or group reads as one where and is in the row too: or binds first. -->
				<span
					class={[
						'flex flex-wrap items-center gap-1.5',
						segment.length > 1 &&
							segments.length > 1 &&
							'rounded-lg px-1 py-0.5 ring-1 ring-divider ring-inset'
					]}
				>
					{#each segment as f, ci (ci)}
						{#if ci > 0}
							{@render joiner(starts[si] + ci - 1, 'or')}
						{/if}
						{@const parts = chipParts(f, { label: labelOf, kind: kindOf, people: ws.people, me })}
						<!-- A click on the chip's text opens the filters to change it: a pointer
						     shortcut, as the Filter button is the keyboard's way there. -->
						<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
						<span
							class="inline-flex max-w-80 min-w-0 cursor-pointer"
							onclick={(e) => !(e.target as Element).closest('button') && filterControl?.edit()}
						>
							<Chip
								label={[parts.label, parts.op, parts.value].filter(Boolean).join(' ')}
								onremove={() => dropFilter(starts[si] + ci)}
							/>
						</span>
					{/each}
				</span>
			{/each}
		</div>
	{/if}

	<main class="relative min-h-0 flex-1" bind:clientHeight={mainH}>
		{#if evalsShown}
			<EvalsTable bind:this={evalsTable} view={evalsView} />
		{:else}
			<!-- Charts on a phone: the charts alone, the names would leave them no room. -->
			<div class={['contents', view === 'charts' && 'max-sm:hidden']}>
				<RunsTable
					bind:this={table}
					mode={view}
					{nameW}
					{primary}
					{onprimaryorder}
					{best}
					stacked={below}
				/>
			</div>
		{/if}
		{#if (chartsShown || prepareCharts) && chartUI}
			<chartUI.ChartsPane
				shown={chartsShown}
				active={(chartsShown || prepareCharts) && fullscreen == null}
				deferCards={prepareCharts}
				warm={prepareCharts}
				{panelHref}
				onfullscreen={openPanel}
				below={below || (predictVisualize && (stacked || phone.current))}
				pack={false}
			/>
		{/if}
		{#if ws.page.total === 0 && narrowed}
			<EmptyState
				class="empty absolute inset-0 z-4 overflow-y-auto bg-background"
				title={t('runs.noneMatch')}
				description={noMatch}
			>
				{#snippet actions()}
					<Button variant="outline" href={hrefWith({ q: null, filters: null, page: null })}>
						{t('runs.showEvery')}
					</Button>
				{/snippet}
			</EmptyState>
		{:else if ws.page.total === 0}
			{@render empty()}
		{:else}
			<!-- The runs' pages float over the table's foot, its last rows scrolling clear (Harry,
			     2026-12-22: overlap, never a band that crops the table). -->
			{#if ws.page.total > ws.meta.pageSize}
				<div class={['absolute bottom-3.5 left-5 z-5 w-fit', PAGER_PILL]}>
					<Pager
						page={ws.page.query.page}
						size={ws.meta.pageSize}
						total={ws.page.total}
						label={t('common.runs')}
						href={(p) => pageHref({ page: p })}
						sizes={PAGE_SIZES}
						onsize={resize}
					/>
				</div>
			{/if}
			<!-- On the name column's edge, above the table and the charts beside it. The Evals table
			     sizes its own run column. -->
			{#if !evalsShown && !phone.current}
				<div
					class={['pointer-events-none absolute top-0 left-0 z-5', !below && 'bottom-0']}
					style:width="{nameW}px"
					style:height={below ? 'var(--table-h)' : null}
				>
					<ResizeHandle
						class="pointer-events-auto"
						value={nameW}
						bounds={NAME_W}
						label={t('runs.resizeNames')}
						onresize={(px) => (nameW = px)}
						oncommit={(px) => saveWidth(NAME_W, px)}
					/>
				</div>
			{/if}
			{#if below}
				<!-- Between the table and the charts below it. -->
				<div class="pointer-events-none absolute inset-x-0 top-0 z-5 h-(--table-h)">
					<ResizeHandle
						class="pointer-events-auto"
						axis="y"
						value={Math.min(tableH, tableHMax)}
						bounds={{ ...TABLE_H, max: tableHMax }}
						label={t('runs.resizeTableAbove')}
						onresize={(px) => (layout.tableH = px)}
						oncommit={(px) => saveWidth(TABLE_H, px)}
					/>
				</div>
			{:else if view === 'visualize'}
				<!-- Between the table and the charts. -->
				<div
					class="pointer-events-none absolute inset-y-0 left-0 z-5"
					style:width="{shownTableW}px"
				>
					<ResizeHandle
						class="pointer-events-auto"
						value={shownTableW}
						bounds={{ ...TABLE_W, min: Math.max(TABLE_W.min, nameW + 160) }}
						label={t('runs.resizeTableBeside')}
						onresize={(px) => (tableW = px)}
						oncommit={(px) => saveWidth(TABLE_W, clampWidth(TABLE_W, px))}
					/>
				</div>
			{/if}
		{/if}
	</main>
</div>

{#if fullscreen != null && chartUI}
	<chartUI.FullscreenPanel
		panel={fullscreen}
		closeHref={hrefWith({ panel: null })}
		prevHref={neighbours.prev != null ? panelHref(neighbours.prev) : null}
		nextHref={neighbours.next != null ? panelHref(neighbours.next) : null}
		onclose={closePanel}
	/>
{/if}

{#if ws.editing != null}
	{#await import('./PanelEditor.svelte') then editor}<editor.default />{/await}
{/if}
{#if !readonly}
	<EditRunDialog />
	<MoveRunsDialog />
	<DeleteRunsDialog />
{/if}

{#snippet joiner(k: number, word: 'and' | 'or')}
	<!-- How two chips join; a click switches this one: and joins them with or, or splits. -->
	<Button
		variant="ghost"
		size="xs"
		class="h-5 px-1 font-normal text-muted-foreground hover:text-foreground"
		aria-label={t(word === 'and' ? 'filters.andSwitch' : 'filters.orSwitch')}
		{@attach hint(t(word === 'and' ? 'filters.matchEither' : 'filters.matchBoth'))}
		onclick={() => flipAfter(k)}
	>
		{t(word === 'and' ? 'filters.and' : 'filters.or')}
	</Button>
{/snippet}
