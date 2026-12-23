import { SERIES_SLOTS } from '@cerulean-works/ui';
import { createContext } from 'svelte';
import { SvelteMap, SvelteSet } from 'svelte/reactivity';
import {
	DEFAULT_X_AXIS,
	mapAt,
	remapped,
	resolveAxis,
	sharedStepMetric,
	type MapSource,
	unmapAt,
	type XAxis
} from '#lib/chart/axes.ts';
import type { ChartStyle } from '#lib/chart/grouping.ts';
import { NO_SMOOTHING, slotOf, type Series, type Smoothing } from '#lib/chart/series.ts';
import { withZoomed, type ZoomCurves } from '#lib/data/zoom-reads.ts';
import type { ResolvedPathname } from '$app/types';
import {
	LIVE_STATES,
	type MetricStream,
	type Owner,
	type PanelDef,
	type ProjectMeta,
	type RunPage,
	type SectionDef
} from '#lib/types.ts';
import { clickSelect } from '#lib/storage.ts';
import { appearance } from '#lib/appearance.svelte.ts';
import { toggle } from '#lib/utils.ts';
import type { People } from './filters.ts';
import {
	type ColumnGroup,
	type ColumnPrefs,
	LOCKED_COLUMNS,
	NO_COLUMN_PREFS,
	arrangeColumns,
	moveColumn,
	moveGroup,
	parseColumnPrefs
} from './columns.ts';
import {
	CUSTOM_PREFIX,
	CUSTOM_SECTION,
	EMPTY_LAYOUT,
	type PanelConfig,
	type PanelLayout,
	arrange,
	clampRows,
	isCustomPanel,
	mergeOrder,
	migrateOrder,
	moveKey,
	panelSmoothing,
	parseLayout,
	pinFirst,
	type PlotSettings,
	ROWS_MAX
} from './layout.ts';
import { resolvePanel, type PanelView } from './panels.ts';
import { workspaceHref } from './url.ts';

export type { PanelConfig, PanelLayout } from './layout.ts';
export type { PanelView } from './panels.ts';

/**
 * Run colors: the library's series tokens (`--series-1` to `--series-12`, a CVD-checked
 * categorical order that the theme lifts on a dark page). A project has far more runs than any
 * palette has distinguishable hues, so colors repeat every 12 runs; identity is recovered through
 * hover, the chart tooltips and the run list rather than color alone. Color follows the run's
 * position in the project, never its rank on the current page, so sorting and paging never
 * repaint a run.
 *
 * The canvas can't draw a `var()`, so in the browser each token is read as the colour it holds
 * under the scheme in force. The server (and a document without the theme) keeps the reference,
 * which the legend's swatches draw as they are.
 */
const read = { dark: false, colors: [] as string[] };
function palette(): string[] {
	const dark = appearance.dark;
	if (read.colors.length && read.dark === dark) return read.colors;
	const style = typeof document === 'undefined' ? null : getComputedStyle(document.documentElement);
	const colors = Array.from({ length: SERIES_SLOTS }, (_, i) => {
		const token = `--series-${i + 1}`;
		return style?.getPropertyValue(token).trim() || `var(${token})`;
	});
	// Kept only once the theme's stylesheet answered, so an early read is asked again.
	if (!colors[0].startsWith('var(')) Object.assign(read, { dark, colors });
	return colors;
}

const runColor = (ordinal: number) => palette()[ordinal % SERIES_SLOTS];

/**
 * Color of the `k`th metric of a panel, when its lines are told apart by metric (one run, as on
 * a run's page): the run palette again, so a panel's first line keeps the first color.
 */
export const metricColor = (k: number) => palette()[k % SERIES_SLOTS];

/** Where a plot is drawn: a grid card, the full-screen panel, or the panel editor's preview. */
export type Surface = 'grid' | 'fullscreen' | 'editor';

export interface Cursor {
	/**
	 * x under the pointer, in the units of `axis`, snapped to the nearest step a line of the
	 * panel logged. Shared so every panel on the same x axis draws the same crosshair and marks
	 * its own points there.
	 */
	step: number;
	/** How far from `step` (in its units) a point reads out: a few pixels of that panel. */
	tol: number;
	/** `XAxis.id` of the panel the pointer is in. */
	axis: string;
	/** Panel the pointer is in. */
	panel: number;
	/** That panel as drawn there (the editor previews unsaved settings). */
	view: PanelView;
	/** Which rendering of that panel owns the pointer. */
	surface: Surface;
	/** Pointer height in that panel's plot, as a share of it from the top: tooltips follow it. */
	fy: number;
	/**
	 * Pointer position across that panel's plot, as a share of it from the left: which side of
	 * their crosshairs the grid's tooltips go (`tipSide`).
	 */
	fx: number;
	/** Page row of the run nearest the pointer, if any. */
	nearest: number | null;
	/** Metric of the line nearest the pointer, if any. */
	line: number | null;
	/**
	 * Per page row, the history row (`_step`) under the pointer, NaN where the run has none:
	 * set when the pointer is in a panel of logged metrics, so panels of logged metrics on other
	 * x axes (another step metric, `_step`, a time) follow it too, each run at its own x there.
	 */
	rows: Float64Array | null;
}

export type XRange = readonly [number, number];

/** A drag-zoom, in the units of the x axis it was made on. */
interface Zoom {
	axis: string;
	range: XRange;
}

/** Plot height of a panel in the grid, unless its section was resized. */
export const PLOT_H = 196;
export const MIN_PLOT_H = 120;
export const MAX_PLOT_H = 720;

/** A group's own keys (026) follow its project's: `flock:panels:acme/bert/groups/12`. */
const scoped = (entity: string, project: string, group?: number | null) =>
	`${entity}/${project}${group == null ? '' : `/groups/${group}`}`;
const layoutKey = (entity: string, project: string, group?: number | null) =>
	`flock:panels:${scoped(entity, project, group)}`;
const columnsKey = (entity: string, project: string) => `flock:columns:${entity}/${project}`;
const hiddenKey = (entity: string, project: string, group?: number | null) =>
	`flock:hidden:${scoped(entity, project, group)}`;

/** Hidden runs kept per project, the latest hidden last: enough for any sweep. */
const HIDDEN_MAX = 5000;

/** `Workspace.editing` while the panel editor creates a new panel. */
export const NEW_PANEL = `${CUSTOM_PREFIX}new`;

/** Runs a project shows when this browser has no hidden runs saved for it: the newest. */
export const NEWEST_SHOWN = 10;

/** The section of system metrics (see `metricSections`). */
export const SYSTEM_SECTION = 'system';

/** Every panel of a section, scrolled rather than paged (Gate 2): as many rows as allowed. */
const DEFAULT_ROWS = ROWS_MAX;

/** A value this browser kept, or null when there's none (or storage is blocked or unreadable). */
function readStored(key: string): unknown {
	try {
		return JSON.parse(localStorage.getItem(key) ?? 'null');
	} catch {
		return null;
	}
}

function store(key: string, value: unknown) {
	try {
		localStorage.setItem(key, JSON.stringify(value));
	} catch {
		// Kept for this visit only.
	}
}

/**
 * Where a workspace's runs come from, when not every run of the project (the Runs page): a
 * group's page (026) shows only the group's members, with the same table and charts.
 */
export interface WorkspaceOptions {
	/** The group whose members are shown; its panel layout and hidden runs are its own. */
	group?: () => number | null;
	/** The page's URL with these search params: where paging, sorting and searching go. */
	href?: (params: URLSearchParams) => ResolvedPathname;
	/**
	 * How the charts draw the runs, when not a line each in the run palette: a group's Group by,
	 * Color by and averaged repeats (see #lib/chart/grouping.ts).
	 */
	style?: () => ChartStyle | null;
}

/** A line the charts draw: one run's (`rows` is just `row`), or the mean of several. */
export interface ChartLine {
	/** The page row hovering and pinning it stands for: its first visible run. */
	row: number;
	/** Visible page rows it is drawn from. */
	rows: readonly number[];
	/** A mean's name, in place of its run's. */
	label: string | null;
}

/** A change to some runs, asked for from a row's menu or for the selection. */
export interface RunDialog {
	kind: 'edit' | 'tag' | 'move' | 'delete';
	ids: string[];
}

/**
 * Client state for one workspace.
 *
 * Server data (`meta`, `page`, `members`) is read through getters so it always reflects the
 * latest load result and is never proxied. Everything here is UI state layered on top;
 * collections are Svelte's reactive Set/Map, so toggling one run only notifies readers of that
 * run's id.
 *
 * Live updates mutate the page in place and then bump a version: per metric for curves (so
 * only panels of metrics that received points repaint) and one for the table.
 */
export class Workspace {
	#meta: () => ProjectMeta;
	#page: () => RunPage;
	#members: () => readonly Owner[];
	#options: WorkspaceOptions;

	/**
	 * Run ids hidden from charts. Kept across pages so a hidden run stays hidden, and in this
	 * browser per project (see `restoreLayout`).
	 */
	readonly hidden = new SvelteSet<string>();
	/** The project `hidden` was read for. */
	#hiddenFor: string | null = null;
	/** Run ids selected in the table, for changing several at once. */
	readonly selected = new SvelteSet<string>();
	/** The open run dialog, if any. */
	dialog = $state.raw<RunDialog | null>(null);
	/**
	 * Runs this tab is deleting or moving away. The page reloads once that lands, so the
	 * stream's `deleted` event for them is not news.
	 */
	// eslint-disable-next-line svelte/prefer-svelte-reactivity -- bookkeeping, never rendered
	readonly removing = new Set<string>();
	/** Page row under the pointer (table row, run list, legend or nearest line). */
	hover = $state<number | null>(null);
	pinnedId = $state<string | null>(null);
	cursor = $state.raw<Cursor | null>(null);

	/** Bumped when live updates change a run's metric definitions. */
	defsVersion = $state(0);
	/**
	 * A panel or section is being moved, or a section resized: plots don't follow the pointer
	 * (no crosshair, no hover) until it's let go.
	 */
	dragging = $state(false);
	/**
	 * Drag-zoom per panel, keyed by panel id: the panel list can differ between pages. The
	 * rest of a panel's settings are kept in its layout (`panelConfig`).
	 */
	readonly zoom = new SvelteMap<string, Zoom>();
	/** Zoomed panels' curves within their range (D264), by panel; see `showZoom`. */
	readonly zoomed = new SvelteMap<string, ZoomCurves>();
	/**
	 * Id of a pinned panel being moved: it goes where it's put, even past unpinned panels, until
	 * it's let go (and the viewer says whether to unpin it, see `unpinAsk`).
	 */
	loosePanel = $state<string | null>(null);
	/** A pinned panel left past unpinned ones, waiting on the viewer to unpin it or put it back. */
	unpinAsk = $state.raw<{ section: string; panel: number; from: number } | null>(null);
	/** Id of the panel open in the panel editor, or `NEW_PANEL` for one being created. */
	editing = $state<string | null>(null);
	readonly collapsed = new SvelteSet<string>();
	/**
	 * Per section, the index of the first panel on the page shown (see `pageAt`): a page number
	 * would show other panels once pages hold more or fewer of them.
	 */
	sectionStart = $state.raw<Readonly<Record<string, number>>>({});
	/** Panel layouts by project, read from this browser once the page is showing. */
	layouts = $state.raw<Readonly<Record<string, PanelLayout>>>({});
	/** Table column settings by project, read from this browser once the page is showing. */
	columnsByProject = $state.raw<Readonly<Record<string, ColumnPrefs>>>({});

	/** Bumped when live points arrive for a metric. */
	readonly metricVersion = new SvelteMap<string, number>();
	/**
	 * Bumped when panels' curves are read after the page (#215, D241, D269): a panel's set range
	 * can then be read in detail (D264), which it couldn't before its curves were in.
	 */
	curvesRead = $state(0);
	/** Bumped when a read of panels' curves ends, read or failed: panels then stop showing it as loading. */
	curvesSettled = $state(0);
	/** Bumped when live updates change table cells or run states. */
	tableVersion = $state(0);
	columnsVersion = $state(0);
	/** Live connection to Flock. */
	connection = $state<'connecting' | 'live' | 'offline'>('connecting');
	/** Runs created since this page was loaded. */
	newRuns = $state(0);
	/** Runs deleted or moved away (elsewhere) since this page was loaded. */
	removedRuns = $state(0);
	/** Metrics first logged since this page was loaded (charted once it is read again). */
	newMetrics = $state(0);
	/** Live runs in the project (from the snapshot, then kept current by the stream). */
	activeRuns = $state(0);

	constructor(
		meta: () => ProjectMeta,
		page: () => RunPage,
		members: () => readonly Owner[] = () => [],
		options: WorkspaceOptions = {}
	) {
		this.#meta = meta;
		this.#page = page;
		this.#members = members;
		this.#options = options;
		this.activeRuns = page().active;
		// Its curves come after everything else (D241): folded until the viewer opens it.
		if (page().layout || page().systemPending) this.collapsed.add(SYSTEM_SECTION);
	}

	get meta() {
		return this.#meta();
	}

	get page() {
		return this.#page();
	}

	/** The group whose members are shown, or null for the project's runs. */
	get group(): number | null {
		return this.#options.group?.() ?? null;
	}

	/** The view's URL with `params`: the project's workspace, or the group's page. */
	href(params: URLSearchParams): ResolvedPathname {
		return (
			this.#options.href?.(params) ?? workspaceHref(this.meta.entity, this.meta.project, params)
		);
	}

	/** How the charts draw the runs, when the page says (a group's); null for a line each. */
	style: ChartStyle | null = $derived.by(() => this.#options.style?.() ?? null);

	/**
	 * Who logged the runs, by id, as the `owner` column has them: the org's members, or the
	 * project's owners for a viewer outside the org.
	 */
	people: People = $derived.by(
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- rebuilt, never mutated
		() => new Map(this.#members().map((m) => [m.id, m]))
	);

	colors = $derived(this.style?.colors ?? this.page.runs.map((r) => runColor(r.ordinal)));

	/** Page rows plotted in charts, in table order. */
	visible = $derived.by(() => {
		const out: number[] = [];
		this.page.runs.forEach((r, i) => {
			if (!this.hidden.has(r.id)) out.push(i);
		});
		return out;
	});

	/**
	 * The lines the charts draw, in table order: each visible run's, but runs the style averages
	 * (`ChartStyle.means`) are one line, of those of them that are visible; only the rows of
	 * `ChartStyle.only`, when the style names some.
	 */
	lines = $derived.by((): ChartLine[] => {
		const means = this.style?.means;
		const only = this.style?.only;
		const visible = only ? this.visible.filter((row) => only.has(row)) : this.visible;
		if (!means?.length) return visible.map((row) => ({ row, rows: [row], label: null }));
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- a lookup, never rendered
		const meanOf = new Map<number, number>();
		means.forEach((m, i) => m.rows.forEach((r) => meanOf.set(r, i)));
		const out: (ChartLine & { rows: number[] })[] = [];
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- a lookup, never rendered
		const at = new Map<number, ChartLine & { rows: number[] }>();
		for (const row of visible) {
			const m = meanOf.get(row);
			if (m === undefined) {
				out.push({ row, rows: [row], label: null });
				continue;
			}
			const line = at.get(m);
			if (line) line.rows.push(row);
			else {
				const made = { row, rows: [row], label: means[m].label };
				at.set(m, made);
				out.push(made);
			}
		}
		// A mean of one visible run is that run's line.
		return out.map((l) => (l.rows.length === 1 ? { ...l, label: null } : l));
	});

	pinned = $derived.by(() => {
		if (this.pinnedId == null) return null;
		const i = this.page.runs.findIndex((r) => r.id === this.pinnedId);
		return i === -1 ? null : i;
	});

	/** The run that is emphasised everywhere: hovered, else pinned. Only visible runs focus. */
	focus = $derived.by(() => {
		const f = this.hover ?? this.pinned;
		return f != null && !this.hidden.has(this.page.runs[f]?.id) ? f : null;
	});

	/**
	 * Version of a panel's curves on this page (of every metric it plots); read it to repaint
	 * on live points. Versions only grow, so their sum changes whenever any of them does.
	 */
	version(view: PanelView) {
		let v = this.defsVersion;
		for (const m of view.metrics) v += this.metricVersion.get(this.meta.metrics[m].key) ?? 0;
		const map = this.axisOf(view).map;
		if (map) v += this.metricVersion.get(map) ?? 0;
		return v;
	}

	// ------------------------------------------------------------------------------------------
	// X axes (see #lib/chart/axes.ts)

	/**
	 * A logged metric's step metric, as the first of the page's runs to log and define the metric
	 * says (`sharedStepMetric`), provided every run that logged it logged that step metric too.
	 * Memoised until the page, a run's definitions or the metric's points change.
	 */
	#steps = $derived.by(() => {
		void this.defsVersion;
		const page = this.page;
		const defs = page.runs.map((r) => r.defs);
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- a memo, never rendered
		const memo = new Map<string, { version: number; step: string | null }>();
		return (key: string) => {
			// Read on every call, so callers repaint when live points change who logged the metric.
			const version = this.metricVersion.get(key) ?? 0;
			const hit = memo.get(key);
			if (hit?.version === version) return hit.step;
			const m = this.metricOf('history', key);
			const step = sharedStepMetric(defs, key, {
				logged: (row) => m !== undefined && !!page.series[slotOf(page.metricCount, row, m)]?.n,
				// The run's line has points on the step metric: a mapping that covers none of the
				// rows the metric was logged on (an eval logged before or after the steps were)
				// would leave the line off the chart as surely as no mapping.
				maps: (row, step) => {
					const s = m === undefined ? null : page.series[slotOf(page.metricCount, row, m)];
					const map = this.#mapping(row, 'history', step);
					return !!s?.n && !!map?.n && remapped(s, step, map).n > 0;
				}
			});
			memo.set(key, { version, step });
			return step;
		};
	});

	/** The step metric `key` is plotted against on "Step", if its runs defined one. */
	stepMetric(key: string): string | null {
		return this.#steps(key);
	}

	/** The x axis a panel plots on: its own choice, else the workspace's. */
	axisOf(view: PanelView): XAxis {
		const first = this.meta.metrics[view.metrics[0]];
		const step = view.stream === 'history' && first ? this.stepMetric(first.key) : null;
		return resolveAxis(view.config.xAxis ?? this.xAxis, view.stream, step);
	}

	/**
	 * What gives run `row`'s x values for mapping `key`: the run's mapping, else the curve of
	 * the metric of that name (a metric chosen as the x axis, or a step metric defined since
	 * the page loaded).
	 */
	#mapping(row: number, stream: PanelView['stream'], key: string): MapSource | null {
		const page = this.page;
		const axis = page.axes[row]?.[stream].get(key);
		if (axis?.n) return axis;
		const m = this.metricOf(stream, key);
		const own = m === undefined ? null : page.series[slotOf(page.metricCount, row, m)];
		return own?.n ? own : (axis ?? null);
	}

	/** When run `row` started, in epoch seconds: its first wall time, of either stream. */
	#startOf(row: number): number {
		const axes = this.page.axes[row];
		const a = axes?.history.get('_timestamp')?.first ?? NaN;
		const b = axes?.system.get('_timestamp')?.first ?? NaN;
		return Number.isNaN(a) ? b : Number.isNaN(b) ? a : Math.min(a, b);
	}

	/**
	 * Run `row`'s curve of metric `m` on `axis`, or null when it has none there. With `zoomed`,
	 * a zoomed panel's curves (D264), the points read for its range replace the page's there.
	 */
	lineSeries(row: number, m: number, axis: XAxis, zoomed?: ZoomCurves | null): Series | null {
		const page = this.page;
		const slot = slotOf(page.metricCount, row, m);
		const part = zoomed?.page === page ? zoomed.series.get(slot) : undefined;
		const s = part ? withZoomed(page.series[slot], part) : page.series[slot];
		if (!s || !axis.map) return s;
		const map = this.#mapping(row, this.meta.metrics[m].stream, axis.map);
		if (!map) return null;
		return remapped(s, axis.id, map, axis.relative ? -this.#startOf(row) : 0);
	}

	/**
	 * Run `row`'s history row (`_step`) at `x` on a logged-metric `axis`, or NaN where the run
	 * has no x values on it. What the crosshair of a panel tells panels on other x axes: a
	 * row means the same to every axis, whatever its step metric is called.
	 */
	historyStepAt(row: number, axis: XAxis, x: number): number {
		return this.ownXAt(row, 'history', axis, x);
	}

	/**
	 * Run `row`'s own x in `stream` (`_step`, or `_runtime` for system metrics) at `x` on
	 * `axis`, or NaN where the run has no x values on it: where a zoom reads (D264).
	 */
	ownXAt(row: number, stream: PanelView['stream'], axis: XAxis, x: number): number {
		if (!axis.map) return x;
		const map = this.#mapping(row, stream, axis.map);
		if (!map?.n) return NaN;
		return unmapAt(map, x, axis.relative ? -this.#startOf(row) : 0);
	}

	/** Run `row`'s x on a logged-metric `axis` at history row `step` (`historyStepAt` back). */
	xAtHistoryStep(row: number, axis: XAxis, step: number): number {
		return this.xAtOwn(row, 'history', axis, step);
	}

	/** Run `row`'s x on `axis` at `x` of its own in `stream` (`ownXAt` back). */
	xAtOwn(row: number, stream: PanelView['stream'], axis: XAxis, x: number): number {
		if (!axis.map) return x;
		const map = this.#mapping(row, stream, axis.map);
		if (!map?.n) return NaN;
		return mapAt(map, x, axis.relative ? -this.#startOf(row) : 0);
	}

	/** A run's current state; reactive to live updates. */
	stateOf(row: number) {
		void this.tableVersion;
		return this.page.runs[row].state;
	}

	/** A run's display name; reactive to live edits. */
	nameOf(row: number) {
		void this.tableVersion;
		return this.page.runs[row].name;
	}

	/** Shared by cell lookups and live updates across this schema. */
	// eslint-disable-next-line svelte/prefer-svelte-reactivity -- a lookup, never mutated after
	columnIndex = $derived(new Map(this.meta.columns.map((col, i) => [col.key, i])));

	/** A run's value in a table column (`tags`, `config.lr`, ...), or undefined without one. */
	cell(row: number, key: string): unknown {
		void this.tableVersion;
		const c = this.columnIndex.get(key);
		if (c === undefined) return undefined;
		const nums = this.page.num[c];
		return nums ? nums[row] : this.page.text[c]?.[row];
	}

	/** Page rows of the selected runs, in table order. */
	selectedRows = $derived.by(() => {
		const out: number[] = [];
		this.page.runs.forEach((r, i) => {
			if (this.selected.has(r.id)) out.push(i);
		});
		return out;
	});

	toggleSelected(row: number) {
		toggle(this.selected, this.page.runs[row].id);
		this.#anchor = this.page.runs[row].id;
	}

	#anchor: string | null = null;

	/** A click on a row's checkbox or, with shift, anywhere on it: shift takes the range from the last click. */
	clickSelected(row: number, shift: boolean) {
		const ids = this.page.runs.map((r) => r.id);
		const id = ids[row];
		const next = clickSelect(this.selected, ids, id, this.#anchor, shift);
		for (const k of [...this.selected]) if (!next.has(k)) this.selected.delete(k);
		for (const k of next) this.selected.add(k);
		this.#anchor = id;
	}

	/** Make sure a row is selected (Shift+arrows), keeping it as the anchor. */
	selectRow(row: number) {
		this.selected.add(this.page.runs[row].id);
		this.#anchor = this.page.runs[row].id;
	}

	/** Select every run on the page, or none if all are already selected. */
	toggleSelectAll() {
		const all = this.selectedRows.length === this.page.runs.length;
		this.selected.clear();
		if (!all) for (const r of this.page.runs) this.selected.add(r.id);
	}

	/** Open a run dialog for one row, or for the selection. */
	openDialog(kind: RunDialog['kind'], row?: number) {
		const ids =
			row == null ? this.selectedRows.map((r) => this.page.runs[r].id) : [this.page.runs[row].id];
		if (ids.length) this.dialog = { kind, ids };
	}

	/** Page rows of runs by id, skipping runs no longer on the page. */
	rowsOf(ids: readonly string[]) {
		const runs = this.page.runs;
		return ids.map((id) => runs.findIndex((r) => r.id === id)).filter((r) => r !== -1);
	}

	isLive(row: number) {
		return LIVE_STATES.has(this.stateOf(row));
	}

	toggleRun(row: number) {
		toggle(this.hidden, this.page.runs[row].id);
		this.#saveHidden();
	}

	/** Show every run on the page, or hide every run if all are already shown. */
	toggleAll() {
		const ids = this.page.runs.map((r) => r.id);
		const allShown = ids.every((id) => !this.hidden.has(id));
		for (const id of ids) {
			if (allShown) this.hidden.add(id);
			else this.hidden.delete(id);
		}
		this.#saveHidden();
	}

	/** Keep the hidden runs, when they were read for this project (not on a run's page). */
	#saveHidden() {
		const key = hiddenKey(this.meta.entity, this.meta.project, this.group);
		if (this.#hiddenFor === key) store(key, [...this.hidden].slice(-HIDDEN_MAX));
	}

	togglePin(row: number) {
		const id = this.page.runs[row].id;
		this.pinnedId = this.pinnedId === id ? null : id;
	}

	// ------------------------------------------------------------------------------------------
	// Panels, as the viewer set them up.

	/** Metric index by stream and key; a system metric can share a logged metric's name. */
	#metricIndex = $derived.by(() => {
		/* eslint-disable svelte/prefer-svelte-reactivity -- rebuilt, never mutated */
		const out: Record<MetricStream, Map<string, number>> = {
			history: new Map(),
			system: new Map()
		};
		/* eslint-enable svelte/prefer-svelte-reactivity */
		this.meta.metrics.forEach((m, i) => out[m.stream].set(m.key, i));
		return out;
	});

	/**
	 * Panel id by the metric keys that used to name panels before system metrics were grouped
	 * (`system.gpu.0.gpu` → `system:gpu.gpu`): for saved orders and old full-screen links.
	 */
	#aliases = $derived.by(() => {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- rebuilt, never mutated
		const out = new Map<string, string>();
		const metrics = this.meta.metrics;
		for (const p of this.meta.panels)
			for (const m of p.metrics) if (metrics[m].key !== p.id) out.set(metrics[m].key, p.id);
		return out;
	});

	/**
	 * Every panel of the page: those of its metrics (`meta.panels`), then those the viewer
	 * added. Panels are numbered by their index here.
	 */
	panelDefs = $derived.by((): PanelDef[] => {
		const custom = this.layout.custom;
		if (!custom.length) return this.meta.panels;
		return [
			...this.meta.panels,
			...custom.map((c): PanelDef => ({
				id: c.id,
				// What it is called when it sets no title and none of its metrics are here.
				title: c.config.metrics.join(', '),
				section: CUSTOM_SECTION,
				stream: 'history',
				format: 'num',
				metrics: []
			}))
		];
	});

	/** Every panel of the page with its settings applied, as `panelDefs` orders them. */
	panels = $derived.by((): PanelView[] => {
		const configs = this.layout.panels;
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- rebuilt, never mutated
		const custom = new Map(this.layout.custom.map((c) => [c.id, c.config]));
		const metrics = this.meta.metrics;
		const index = this.#metricIndex;
		return this.panelDefs.map((p) =>
			resolvePanel(p, custom.get(p.id) ?? configs[p.id], metrics, (stream, key) =>
				index[stream].get(key)
			)
		);
	});

	/** Index of a panel by id (or by a metric key it plots, from older links); -1 for none. */
	findPanel(id: string) {
		const panels = this.panelDefs;
		const i = panels.findIndex((p) => p.id === id);
		if (i !== -1) return i;
		const alias = this.#aliases.get(id);
		return alias ? panels.findIndex((p) => p.id === alias) : -1;
	}

	/** Metric index of `key` in a stream, if this page has it. */
	metricOf(stream: MetricStream, key: string) {
		return this.#metricIndex[stream].get(key);
	}

	/**
	 * Whether a panel's lines are colored by metric rather than by run: when it plots several
	 * metrics of one run, as W&B does. With several runs, run colors stay (a run keeps its color
	 * everywhere), and the legend and tooltips name each line's metric.
	 */
	byMetric(view: PanelView) {
		return view.metrics.length > 1 && this.visible.length <= 1;
	}

	/** Color of a panel's line for run `row` and its `k`th metric. */
	lineColor(view: PanelView, row: number, k: number) {
		return this.byMetric(view) ? metricColor(k) : this.colors[row];
	}

	/** A panel's settings (empty without any). */
	panelConfig(panel: number): PanelConfig {
		return this.panels[panel].config;
	}

	/**
	 * Replace a panel's settings; empty or null goes back to its defaults. An added panel's
	 * settings must name its metrics: without any, they're left as they are.
	 */
	setPanelConfig(panel: number, config: PanelConfig | null) {
		const id = this.panelDefs[panel].id;
		if (isCustomPanel(id)) {
			const metrics = config?.metrics;
			if (!metrics?.length) return;
			const custom = this.layout.custom.map((c) =>
				c.id === id ? { id, config: { ...config, metrics } } : c
			);
			this.#saveLayout({ ...this.layout, custom });
			return;
		}
		const next = { ...this.layout.panels };
		if (config && Object.keys(config).length) next[id] = config;
		else delete next[id];
		this.#saveLayout({ ...this.layout, panels: next });
	}

	/** Open a panel in the panel editor. */
	editPanel(panel: number) {
		this.cursor = null;
		this.editing = this.panelDefs[panel].id;
	}

	/** Open the panel editor on a new line plot, which `addPanel` adds once it's created. */
	newPanel() {
		this.cursor = null;
		this.editing = NEW_PANEL;
	}

	/** Whether a panel is one the viewer added (and can delete). */
	isCustom(panel: number) {
		return isCustomPanel(this.panelDefs[panel]?.id ?? '');
	}

	/** Add a line plot of `config.metrics`, last in its section; its id. */
	addPanel(config: PanelConfig & { metrics: readonly string[] }): string {
		let id: string;
		do id = `${CUSTOM_PREFIX}${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
		while (this.layout.custom.some((c) => c.id === id));
		this.#saveLayout({ ...this.layout, custom: [...this.layout.custom, { id, config }] });
		return id;
	}

	/** Delete a panel the viewer added, with where it was put and pinned. */
	deletePanel(panel: number) {
		const id = this.panelDefs[panel]?.id;
		if (!id || !isCustomPanel(id)) return;
		const { custom, order, pinned } = this.layout;
		this.#saveLayout({
			...this.layout,
			custom: custom.filter((c) => c.id !== id),
			order: Object.fromEntries(
				Object.entries(order).map(([k, ids]) => [k, ids.filter((p) => p !== id)])
			),
			pinned: pinned.filter((p) => p !== id)
		});
		this.zoom.delete(id);
		if (this.editing === id) this.editing = null;
	}

	isLog(panel: number) {
		return this.panels[panel].config.log ?? false;
	}

	toggleLog(panel: number) {
		const { log, ...rest } = this.panelConfig(panel);
		this.setPanelConfig(panel, log ? rest : { ...rest, log: true });
	}

	/**
	 * The panel's drag-zoom on `axis` (by default the one it plots on), if the viewer zoomed
	 * in there. Switching axes leaves a zoom behind rather than misreading its units.
	 */
	zoomOf(panel: number, axis?: string): XRange | null {
		const view = this.panels[panel];
		if (!view) return null; // a panel being created
		const zoom = this.zoom.get(view.id);
		return zoom?.axis === (axis ?? this.axisOf(view).id) ? zoom.range : null;
	}

	/**
	 * Zoom a panel in on `axis` (by default the one it plots on); null goes back to its x range
	 * (set in its settings, else the data's).
	 */
	setZoom(panel: number, range: XRange | null, axis?: string) {
		const view = this.panels[panel];
		if (!view) return;
		if (range) this.zoom.set(view.id, { axis: axis ?? this.axisOf(view).id, range });
		else this.zoom.delete(view.id);
	}

	/** This project's panel layout. */
	get layout(): PanelLayout {
		return this.layouts[layoutKey(this.meta.entity, this.meta.project, this.group)] ?? EMPTY_LAYOUT;
	}

	// ------------------------------------------------------------------------------------------
	// Line plot settings for panels that don't set their own, kept with the layout.

	/** Smoothing of panels that don't set their own. */
	get smoothing(): Smoothing {
		return panelSmoothing(this.layout.settings) ?? NO_SMOOTHING;
	}

	set smoothing(s: Smoothing) {
		this.#saveSettings({
			smoothingType: s.type,
			smoothing: s.type === 'none' ? undefined : s.param
		});
	}

	get showOriginal(): boolean {
		return this.layout.settings.showOriginal ?? true;
	}

	set showOriginal(on: boolean) {
		this.#saveSettings({ showOriginal: on });
	}

	get ignoreOutliers(): boolean {
		return this.layout.settings.ignoreOutliers ?? false;
	}

	set ignoreOutliers(on: boolean) {
		this.#saveSettings({ ignoreOutliers: on });
	}

	/** Whether panels of logged metrics that don't set their own forecast their runs. */
	get forecast(): boolean {
		return this.layout.settings.forecast ?? false;
	}

	set forecast(on: boolean) {
		this.#saveSettings({ forecast: on });
	}

	/** The x axis of panels that don't set their own: one of `X_AXES`, or a metric key. */
	get xAxis(): string {
		return this.layout.settings.xAxis ?? DEFAULT_X_AXIS;
	}

	set xAxis(axis: string) {
		this.#saveSettings({ xAxis: axis });
	}

	/** Rows of panels a section's page shows, unless the section was resized. */
	get defaultRows(): number {
		return this.layout.settings.rows ?? DEFAULT_ROWS;
	}

	set defaultRows(rows: number) {
		this.#saveSettings({ rows: clampRows(rows) });
	}

	/** Change some of the line plot settings; undefined goes back to the default. */
	#saveSettings(changes: PlotSettings) {
		const settings: Record<string, unknown> = { ...this.layout.settings, ...changes };
		for (const k of Object.keys(settings)) if (settings[k] === undefined) delete settings[k];
		this.#saveLayout({ ...this.layout, settings });
	}

	/** A section's saved panel order, in today's panel ids. */
	#orderOf(section: string): readonly string[] {
		const saved = this.layout.order[section];
		const aliases = this.#aliases;
		return saved && aliases.size ? migrateOrder(saved, (k) => aliases.get(k)) : (saved ?? []);
	}

	/** Ids of the pinned panels. */
	pinnedPanels = $derived.by((): ReadonlySet<string> => {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- rebuilt, never mutated
		return new Set(this.layout.pinned);
	});

	/**
	 * Sections in the viewer's order, with their panels in the viewer's order: pinned ones first
	 * (but one being moved, `loosePanel`).
	 */
	sections = $derived.by((): SectionDef[] => {
		const { order, sections } = this.layout;
		const panels = this.panelDefs;
		const pinned = this.pinnedPanels;
		const loose = this.loosePanel;
		let all = this.meta.sections;
		let saved = sections;
		const added = this.layout.custom.length;
		if (added) {
			// Added panels go in a section of their own, first unless the viewer moved it.
			const from = this.meta.panels.length;
			const custom = {
				key: CUSTOM_SECTION,
				panels: Array.from({ length: added }, (_, k) => from + k)
			};
			all = [custom, ...all];
			if (!saved.includes(CUSTOM_SECTION)) saved = [CUSTOM_SECTION, ...saved];
		}
		const arranged = arrange(all, (s) => s.key, saved);
		// System metrics always come last, whatever order was saved (D241).
		const system = arranged.findIndex((s) => s.key === SYSTEM_SECTION);
		if (system >= 0 && system < arranged.length - 1) arranged.push(...arranged.splice(system, 1));
		return arranged.map((sec) => {
			let of = order[sec.key]
				? arrange(sec.panels, (p) => panels[p].id, this.#orderOf(sec.key))
				: sec.panels;
			if (sec.panels.some((p) => pinned.has(panels[p].id))) {
				// eslint-disable-next-line svelte/prefer-svelte-reactivity -- a lookup, never rendered
				const index = new Map(of.map((p) => [panels[p].id, p]));
				of = pinFirst([...index.keys()], pinned, loose).map((id) => index.get(id)!);
			}
			return of === sec.panels ? sec : { ...sec, panels: of };
		});
	});

	/**
	 * Read this project's layout (with the line plot settings), column settings and hidden runs
	 * from the browser. Called after hydration, so the page the server rendered (in the default
	 * layout) is what hydrates. A run's own page (`hidden` false) leaves out the hidden runs, so
	 * the run it shows is never hidden. A project with no hidden runs saved plots only its
	 * `NEWEST_SHOWN` newest runs of the page; a group plots all of its runs.
	 *
	 * A group's layout is its own (D222), and starts as a copy of its project's.
	 */
	restoreLayout({ hidden: withHidden = true } = {}) {
		const { entity, project } = this.meta;
		const group = this.group;
		const key = layoutKey(entity, project, group);
		if (!(key in this.layouts)) {
			const saved =
				readStored(key) ?? (group == null ? null : readStored(layoutKey(entity, project)));
			this.layouts = { ...this.layouts, [key]: parseLayout(saved) };
		}
		const hidden = hiddenKey(entity, project, group);
		if (withHidden && this.#hiddenFor !== hidden) {
			this.#hiddenFor = hidden;
			this.hidden.clear();
			const saved = readStored(hidden);
			if (Array.isArray(saved)) {
				for (const id of saved) if (typeof id === 'string') this.hidden.add(id);
			} else if (group == null) {
				// Opened here for the first time: only its newest runs are plotted, and that's
				// kept like any other choice.
				const newest = this.page.runs
					.toSorted((a, b) => b.ordinal - a.ordinal)
					.slice(0, NEWEST_SHOWN);
				for (const r of this.page.runs) if (!newest.includes(r)) this.hidden.add(r.id);
				this.#saveHidden();
			}
		}
		const cols = columnsKey(entity, project);
		if (!(cols in this.columnsByProject))
			this.columnsByProject = {
				...this.columnsByProject,
				[cols]: parseColumnPrefs(readStored(cols))
			};
	}

	#saveLayout(layout: PanelLayout, persist = true) {
		const key = layoutKey(this.meta.entity, this.meta.project, this.group);
		this.layouts = { ...this.layouts, [key]: layout };
		if (persist) store(key, layout);
	}

	/**
	 * Move a panel to `to`, an index into its section's (arranged) panels. An unpinned panel
	 * stays behind the pinned ones; a pinned one stays with them unless it's `loosePanel`.
	 * Whether it moved.
	 */
	movePanel(section: string, panel: number, to: number): boolean {
		const sec = this.sections.find((s) => s.key === section);
		if (!sec) return false;
		const ids = sec.panels.map((p) => this.panelDefs[p].id);
		const id = this.panelDefs[panel].id;
		const pins = ids.filter((k) => k !== id && this.pinnedPanels.has(k)).length;
		if (!this.pinnedPanels.has(id)) to = Math.max(to, pins);
		else if (this.loosePanel !== id) to = Math.min(to, pins);
		const from = sec.panels.indexOf(panel);
		const moved = moveKey(ids, from, to);
		if (from === -1 || moved[from] === ids[from]) return false;
		// Saved in today's ids, so metric keys of an older layout are replaced as it's saved.
		this.#saveLayout({
			...this.layout,
			order: { ...this.layout.order, [section]: mergeOrder(this.#orderOf(section), moved) }
		});
		return true;
	}

	isPinned(panel: number) {
		return this.pinnedPanels.has(this.panelDefs[panel].id);
	}

	/** Pin a panel to the front of its section, or unpin it (it goes behind those still pinned). */
	togglePinned(panel: number) {
		const { id, section } = this.panelDefs[panel];
		const pinned = this.layout.pinned.filter((k) => k !== id);
		if (pinned.length === this.layout.pinned.length) {
			this.#saveLayout({ ...this.layout, pinned: [...pinned, id] });
			this.movePanel(section, panel, 0);
		} else this.#saveLayout({ ...this.layout, pinned });
	}

	/**
	 * Once a pinned panel being moved (`loosePanel`) is let go: kept where it is if no unpinned
	 * panel is before it; otherwise the viewer is asked to unpin it (`unpinAsk`). `from` is where
	 * it was, to put it back.
	 */
	settlePinned(section: string, panel: number, from: number) {
		const panels = this.sections.find((s) => s.key === section)?.panels ?? [];
		const at = panels.indexOf(panel);
		const past = panels.slice(0, at).some((p) => !this.isPinned(p));
		if (past) this.unpinAsk = { section, panel, from };
		else this.loosePanel = null;
	}

	/** Answer `unpinAsk`: unpin the panel where it was left, or put it back with the pinned. */
	answerUnpin(unpin: boolean) {
		const ask = this.unpinAsk;
		if (!ask) return;
		if (unpin) {
			const id = this.panelDefs[ask.panel].id;
			this.#saveLayout({ ...this.layout, pinned: this.layout.pinned.filter((k) => k !== id) });
		} else this.movePanel(ask.section, ask.panel, ask.from);
		this.loosePanel = null;
		this.unpinAsk = null;
	}

	/** Move a section to `to`, an index into the (arranged) sections. */
	moveSection(section: string, to: number) {
		const keys = this.sections.map((s) => s.key);
		const from = keys.indexOf(section);
		const moved = moveKey(keys, from, to);
		if (from === -1 || moved[from] === keys[from]) return;
		this.#saveLayout({ ...this.layout, sections: mergeOrder(this.layout.sections, moved) });
	}

	/** Plot height of a section's panels. */
	heightOf(section: string) {
		return this.layout.height[section] ?? PLOT_H;
	}

	/**
	 * Resize a section's panels; null goes back to the default height. `persist` false while
	 * a drag is still going: it's saved once, when the drag ends.
	 */
	setHeight(section: string, px: number | null, persist = true) {
		const next = { ...this.layout.height };
		if (px == null) delete next[section];
		else next[section] = Math.round(Math.max(MIN_PLOT_H, Math.min(MAX_PLOT_H, px)));
		this.#saveLayout({ ...this.layout, height: next }, persist);
	}

	/** Rows of panels a section's page shows (it may have fewer to show). */
	sectionRows(section: string) {
		return this.layout.rows[section] ?? this.defaultRows;
	}

	/**
	 * Show more or fewer rows of a section's panels; null goes back to the default. `persist`
	 * false while a drag is still going: it's saved once, when the drag ends.
	 */
	setSectionRows(section: string, rows: number | null, persist = true) {
		const next = { ...this.layout.rows };
		if (rows == null) delete next[section];
		else next[section] = clampRows(rows);
		this.#saveLayout({ ...this.layout, rows: next }, persist);
	}

	// ------------------------------------------------------------------------------------------
	// Table columns the viewer hid or moved, kept per project in this browser.

	/** This project's column settings. */
	columnPrefs = $derived(
		this.columnsByProject[columnsKey(this.meta.entity, this.meta.project)] ?? NO_COLUMN_PREFS
	);

	/** Keys of this project's hidden columns: the viewer's, and held-out ones not shown (040). */
	hiddenColumns = $derived.by((): ReadonlySet<string> => {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- replaced, never mutated
		const out = new Set(this.columnPrefs.hidden);
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- a lookup, never mutated
		const shown = new Set(this.columnPrefs.shown);
		for (const c of this.meta.columns) if (c.heldout && !shown.has(c.key)) out.add(c.key);
		return out;
	});

	/** Indices into `meta.columns` of every column, in the viewer's order. */
	arrangedColumns = $derived(arrangeColumns(this.meta.columns, this.columnPrefs));

	/** Whether the viewer's order differs from the default one. */
	columnsMoved = $derived.by(() => {
		const def = arrangeColumns(this.meta.columns, NO_COLUMN_PREFS);
		return this.arrangedColumns.some((c, i) => c !== def[i]);
	});

	/** Indices into `meta.columns` of the columns the table shows, in order. */
	shownColumns = $derived.by(() => {
		const hidden = this.hiddenColumns;
		return this.arrangedColumns.filter((i) => {
			const key = this.meta.columns[i].key;
			return !hidden.has(key) || LOCKED_COLUMNS.has(key);
		});
	});

	/** Show or hide some columns (the locked ones always show). */
	setColumnsHidden(keys: readonly string[], hide: boolean) {
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- drafts, saved as lists
		const [hidden, shown] = [new Set(this.columnPrefs.hidden), new Set(this.columnPrefs.shown)];
		for (const k of keys) {
			if (hide && !LOCKED_COLUMNS.has(k)) {
				hidden.add(k);
				shown.delete(k);
			} else {
				hidden.delete(k);
				// A held-out column is shown only once the viewer asks for it.
				const c = this.columnIndex.get(k);
				if (c !== undefined && this.meta.columns[c].heldout) shown.add(k);
			}
		}
		this.#saveColumns({ ...this.columnPrefs, hidden: [...hidden], shown: [...shown] });
	}

	/** Show every column again, the held-out ones too. */
	showAllColumns() {
		const shown = this.meta.columns.filter((c) => c.heldout).map((c) => c.key);
		// eslint-disable-next-line svelte/prefer-svelte-reactivity -- saved as a list
		const kept = new Set([...this.columnPrefs.shown, ...shown]);
		this.#saveColumns({ ...this.columnPrefs, hidden: [], shown: [...kept] });
	}

	/**
	 * Move the child at `from` of a column folder (a group's id, or a folder's) to `to`, among
	 * the arranged columns, or among the columns `keys` lists in their order (a view showing only
	 * some, as the Evals preset does; the others keep their places). A folder moves with its
	 * columns; nothing leaves its folder.
	 */
	moveColumn(parent: string, from: number, to: number, keys?: readonly string[]) {
		const arranged = keys
			? keys.flatMap((k) => this.meta.columns.find((c) => c.key === k) ?? [])
			: this.arrangedColumns.map((i) => this.meta.columns[i]);
		// A subset's moves fill its slots in the whole table's order, so no other column shifts.
		const saved = keys
			? this.arrangedColumns.map((i) => this.meta.columns[i].key)
			: this.columnPrefs.order;
		const order = moveColumn(arranged, saved, parent, from, to);
		if (order) this.#saveColumns({ ...this.columnPrefs, order });
	}

	/** Move a column group to `to`, an index into the (arranged) groups. */
	moveColumnGroup(group: ColumnGroup, to: number) {
		const arranged = this.arrangedColumns.map((i) => this.meta.columns[i]);
		const groups = moveGroup(arranged, this.columnPrefs.groups, group, to);
		if (groups) this.#saveColumns({ ...this.columnPrefs, groups });
	}

	/**
	 * Put the columns back in their default order (hidden ones stay hidden), or only those `keys`
	 * lists, leaving the others as they were moved.
	 */
	resetColumnOrder(keys?: readonly string[]) {
		const order = keys ? this.columnPrefs.order.filter((k) => !keys.includes(k)) : [];
		this.#saveColumns({ ...this.columnPrefs, order, groups: keys ? this.columnPrefs.groups : [] });
	}

	#saveColumns(prefs: ColumnPrefs) {
		const key = columnsKey(this.meta.entity, this.meta.project);
		this.columnsByProject = { ...this.columnsByProject, [key]: prefs };
		store(key, prefs);
	}

	toggleSection(key: string) {
		toggle(this.collapsed, key);
	}

	/** Show the page of a section's panels that starts at panel `start`. */
	setSectionStart(key: string, start: number) {
		this.sectionStart = { ...this.sectionStart, [key]: start };
	}
}

export const [getWorkspace, setWorkspace] = createContext<Workspace>();
