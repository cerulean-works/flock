import type { XAxis } from '#lib/chart/axes.ts';
import type { MetricStream, ProjectMeta, RunPage, WorkspaceData } from '#lib/types.ts';
import type { PanelView, Workspace, XRange } from '#lib/workspace/workspace.svelte.ts';
import { ProjectCurves } from './project-curves.ts';
import { savedBytes, saveBytes, storageGeneration } from './workspace-storage.ts';
import { curveNamespaces, forgetProject, projectUrl } from './cache.ts';
import { mergeCurves } from './pending.ts';
import { decodeWorkspace } from './snapshot.ts';
import { curvesRead, historyRead, ZoomReads, zoomRequest } from './zoom-reads.ts';

const covered = new WeakMap<RunPage, Set<number>>();
const projections = new WeakMap<RunPage, ProjectCurves>();
const plottedRows = (ws: Workspace) => ws.lines.flatMap((line) => line.rows);
const predictive = (ws: Workspace) =>
	ws.page.layout === 'charts' && ws.group == null && !ws.page.historyOf;

function projectCurves(ws: Workspace) {
	const { meta, page } = ws;
	let queue = projections.get(page);
	if (!queue) {
		const signal = signalFor(page);
		let pairs = covered.get(page);
		if (!pairs) covered.set(page, (pairs = new Set()));
		queue = new ProjectCurves(
			page.runs.length,
			(m) => meta.metrics[m].stream,
			async (metrics, rows, stream) => {
				const fetched = await readCurves(meta, page, stream, metrics, signal, rows);
				if (signal.aborted) return;
				const keys = mergeCurves(meta, page, fetched);
				for (const key of keys) ws.metricVersion.set(key, (ws.metricVersion.get(key) ?? 0) + 1);
				if (keys.size) ws.curvesRead++;
			},
			() => ws.curvesSettled++,
			signal,
			pairs
		);
		projections.set(page, queue);
	}
	return queue;
}

/** Replace speculative work when the section page, order, axis or run selection changes. */
export function warmPanels(ws: Workspace, panels: number[]) {
	if (!predictive(ws)) return;
	const metrics = panels.flatMap((p) => {
		const view = ws.panels[p];
		const axis = ws.axisOf(view);
		const x = axis.map ? ws.metricOf(view.stream, axis.map) : undefined;
		return x === undefined ? view.metrics : [...view.metrics, x];
	});
	projectCurves(ws).warm([...new Set(metrics)], plottedRows(ws));
}

const sessions = new WeakMap<RunPage, AbortController>();
const completed = new WeakMap<RunPage, Set<number>>();
/** Metrics whose last read failed; showing their panel again reads them again. */
const failedReads = new WeakMap<RunPage, Set<number>>();
const columnReads = new WeakMap<RunPage, Map<number, Promise<void>>>();
const pendingChanges = new WeakMap<RunPage, Map<number, Map<number, unknown>>>();

function signalFor(page: RunPage) {
	let controller = sessions.get(page);
	if (!controller) sessions.set(page, (controller = new AbortController()));
	return controller.signal;
}

export function releasePageReads(page: RunPage) {
	sessions.get(page)?.abort();
	sessions.delete(page);
	projections.delete(page);
	columnReads.delete(page);
	pendingChanges.delete(page);
	curveQueue.delete(page);
	zoomReads.get(page)?.stop();
	zoomReads.delete(page);
}

/** Preserve a live change received while a column's earlier database read was in flight. */
export function rememberCell(page: RunPage, col: number, row: number, value: unknown) {
	pendingChanges.get(page)?.get(col)?.set(row, value);
}

export async function loadColumns(
	fetchFn: typeof fetch,
	{ meta, page }: WorkspaceData,
	indices: readonly number[],
	group?: number | null
) {
	if (!page.layout || !page.runs.length) return;
	let reads = columnReads.get(page);
	if (!reads) columnReads.set(page, (reads = new Map()));
	const needed = [...new Set(indices)].filter((i) => i >= 0 && !page.num[i] && !page.text[i]);
	const missing = needed.filter((i) => !reads.has(i));
	if (missing.length) {
		const signal = signalFor(page);
		let changes = pendingChanges.get(page);
		if (!changes) pendingChanges.set(page, (changes = new Map()));
		for (const i of missing) changes.set(i, new Map());
		const ids = page.runs.map((run) => run.id);
		const base = projectUrl(meta.entity, meta.project);
		const url = group == null ? base : `${base}/groups/${group}`;
		const request = (async () => {
			const res = await fetchFn(`${url}/runs/query`, {
				method: 'POST',
				signal,
				headers: { 'content-type': 'application/json' },
				body: JSON.stringify({
					filter: { name: { $in: ids } },
					limit: ids.length,
					literal_columns: true,
					columns: missing.map((i) => meta.columns[i].key)
				})
			});
			if (!res.ok) throw new Error(`Could not read columns (${res.status})`);
			const body: { ids: string[]; data: Record<string, unknown[]> } = await res.json();
			if (signal.aborted) return;
			const rows = new Map(body.ids.map((id, i) => [id, i]));
			for (const c of missing) {
				const col = meta.columns[c];
				const values = body.data[col.key];
				const cells: unknown[] = ids.map((id) => values?.[rows.get(id) ?? -1] ?? null);
				for (const [r, value] of changes.get(c) ?? []) cells[r] = value;
				if (['time', 'duration', 'user', 'num'].includes(col.kind))
					page.num[c] = Float64Array.from(cells, (v) => (typeof v === 'number' ? v : NaN));
				else page.text[c] = cells;
			}
		})().finally(() => {
			for (const c of missing) {
				reads.delete(c);
				changes.delete(c);
			}
		});
		for (const c of missing) reads.set(c, request);
	}
	await Promise.all(needed.map((i) => reads.get(i)));
}

export function showColumns(ws: Workspace, indices: readonly number[]) {
	const page = ws.page;
	if (!page.layout || !indices.some((i) => i >= 0 && !page.num[i] && !page.text[i])) return;
	void loadColumns(fetch, { meta: ws.meta, page }, indices, ws.group)
		.then(() => {
			if (page === ws.page) {
				ws.tableVersion++;
				ws.columnsVersion++;
			}
		})
		.catch((err) => {
			if (err.name !== 'AbortError') console.error('Reading table columns failed', err);
		});
}

interface CurveQueue {
	pending: Set<number>;
	reading: Set<number>;
	scheduled: boolean;
}

const curveQueue = new WeakMap<RunPage, CurveQueue>();

/**
 * Whether metric `m`'s curves are still to be read when its panel is shown: every metric of a
 * projected page (#215), and deferred streams on run and comparison pages.
 */
const readOnShow = (meta: ProjectMeta, page: RunPage, m: number) =>
	!!page.layout ||
	(meta.metrics[m]?.stream === 'history' ? !!page.historyPending : !!page.systemPending);

/**
 * Where a panel's curves are: still to be read or being read (`loading`), last read failed
 * (`failed`), or in (`ready`), when its runs simply logged none of them.
 */
export function curvesState(
	ws: Workspace,
	metrics: readonly number[]
): 'loading' | 'failed' | 'ready' {
	void ws.curvesSettled; // asked again when a read ends
	const page = ws.page;
	if (!page.runs.length) return 'ready';
	if (predictive(ws)) {
		const rows = plottedRows(ws);
		return rows.length ? (projections.get(page)?.state(metrics, rows) ?? 'loading') : 'ready';
	}
	const done = completed.get(page);
	const failed = failedReads.get(page);
	let state: 'ready' | 'failed' = 'ready';
	for (const m of metrics) {
		if (!readOnShow(ws.meta, page, m) || done?.has(m)) continue;
		if (!failed?.has(m)) return 'loading';
		state = 'failed';
	}
	return state;
}

/** Include a metric used as x even when it has no panel of its own. */
export function showPanelCurves(ws: Workspace, view: PanelView, axis: XAxis) {
	const x = axis.map ? ws.metricOf(view.stream, axis.map) : undefined;
	showCurves(ws, x === undefined ? view.metrics : [...view.metrics, x]);
}

/** Coalesce panels becoming visible in the same frame; remember empty series as well. */
export function showCurves(ws: Workspace, metrics: readonly number[]) {
	const page = ws.page;
	const meta = ws.meta;
	if (predictive(ws)) {
		projectCurves(ws).show(metrics, plottedRows(ws));
		return;
	}
	if (!(page.layout || page.systemPending || page.historyPending) || !page.runs.length) return;
	let done = completed.get(page);
	if (!done) completed.set(page, (done = new Set()));
	let queue = curveQueue.get(page);
	if (!queue)
		curveQueue.set(page, (queue = { pending: new Set(), reading: new Set(), scheduled: false }));
	for (const m of metrics)
		if (readOnShow(meta, page, m) && !done.has(m) && !queue.reading.has(m)) queue.pending.add(m);
	if (queue.scheduled || !queue.pending.size) return;
	queue.scheduled = true;
	const signal = signalFor(page);
	const state = queue;
	const loaded = done;
	requestAnimationFrame(() => {
		state.scheduled = false;
		if (signal.aborted) return;
		const batch = [...state.pending];
		state.pending.clear();
		let failed = failedReads.get(page);
		if (!failed) failedReads.set(page, (failed = new Set()));
		const failures = failed;
		for (const m of batch) {
			state.reading.add(m);
			failures.delete(m);
		}
		for (const stream of ['history', 'system'] as const) {
			const indices = batch.filter((m) => meta.metrics[m].stream === stream);
			if (!indices.length) continue;
			const read = page.historyOf
				? readHistories(meta, page, stream, indices, signal)
				: readCurves(meta, page, stream, indices, signal).then((fetched) =>
						signal.aborted ? new Set<string>() : mergeCurves(meta, page, fetched)
					);
			void read
				.then((keys) => {
					if (signal.aborted) return;
					for (const m of indices) loaded.add(m);
					for (const key of keys) ws.metricVersion.set(key, (ws.metricVersion.get(key) ?? 0) + 1);
					if (keys.size) ws.curvesRead++;
				})
				.catch((err) => {
					if (signal.aborted) return;
					console.error('Reading panel curves failed', err);
					for (const m of indices) failures.add(m);
				})
				.finally(() => {
					for (const m of indices) state.reading.delete(m);
					if (!signal.aborted) ws.curvesSettled++;
				});
		}
	});
}

async function readCurves(
	meta: ProjectMeta,
	page: RunPage,
	stream: MetricStream,
	indices: number[],
	signal: AbortSignal,
	rows?: number[]
) {
	const runs = rows ? rows.map((r) => page.runs[r]) : page.runs;
	const params = new URLSearchParams({ runs: runs.map((r) => r.id).join(',') });
	if (stream === 'system') {
		params.set('system', 'true');
		params.set('history', 'false');
		if (page.systemPoints) params.set('system_points', String(page.systemPoints));
	} else if (page.points) params.set('points', String(page.points));
	for (const i of indices) params.append('keys', meta.metrics[i].key);
	const namespace = curveNamespaces.get(page);
	const key =
		namespace && rows && runs.every((run) => run.instance)
			? `${namespace}|curves?${params}`
			: undefined;
	// Rewind advances the server line cursor even if the new history has as many points.
	const version = () =>
		JSON.stringify(
			runs.map((run) => [run.instance, stream === 'system' ? run.systemLines : run.lines, run.defs])
		);
	const stamp = key ? version() : '';
	const started = storageGeneration();
	const cached = key && (await savedBytes(key, stamp));
	signal.throwIfAborted();
	if (cached && stamp === version()) return decodeWorkspace(cached, page.query);
	const res = await fetch(`${projectUrl(meta.entity, meta.project)}/curves?${params}`, { signal });
	if (!res.ok) {
		if ([401, 403, 404].includes(res.status)) forgetProject(meta.entity, meta.project);
		throw new Error(`Could not read curves (${res.status})`);
	}
	const bytes = await res.arrayBuffer();
	const data = decodeWorkspace(bytes, page.query);
	// A run can append between the catalog and the curve read.
	const returned = new Map(data.page.runs.map((r) => [r.id, r]));
	const cursor = stream === 'system' ? 'systemLines' : 'lines';
	if (
		key &&
		stamp === version() &&
		runs.every((r) => {
			const actual = returned.get(r.id);
			return actual?.instance === r.instance && actual?.[cursor] === r[cursor];
		})
	)
		void saveBytes(key, stamp, bytes, started);
	return data;
}

/** Each stream's first successful read fills its mappings; live events extend them. */
const mappingsRead = { history: new WeakSet<RunPage>(), system: new WeakSet<RunPage>() };

/**
 * Read `indices` of `stream` from each run's own history, as a run's page and evals compare
 * read their curves (`RunPage.historyOf`), at the page's cap with envelopes (D248), and merge
 * them into the page, live points kept after them. Returns the keys of the metrics and axes
 * that got any. The first read of each stream includes the runs' axis mappings.
 */
async function readHistories(
	meta: ProjectMeta,
	page: RunPage,
	stream: MetricStream,
	indices: number[],
	signal: AbortSignal
): Promise<Set<string>> {
	const keys = indices.map((i) => meta.metrics[i].key);
	const mappings = !mappingsRead[stream].has(page);
	const params = new URLSearchParams({ stream, mappings: String(mappings) });
	for (const key of keys) params.append('keys', key);
	const points = stream === 'system' ? page.systemPoints : page.points;
	if (points) params.set('max_points', String(points));
	const reads = page.runs.map(async (run, r) => {
		const where = page.historyOf?.[r];
		if (!where) return null;
		const path = `${projectUrl(where.entity, where.project)}/runs/${encodeURIComponent(run.id)}/curves?${params}`;
		const res = await fetch(path, { signal });
		if (!res.ok) throw new Error(`Could not read curves (${res.status})`);
		return decodeWorkspace(await res.arrayBuffer(), page.query);
	});
	const fetched = await Promise.all(reads);
	const touched = new Set<string>();
	if (signal.aborted) return touched;
	if (mappings) mappingsRead[stream].add(page);
	fetched.forEach((history, r) => {
		if (history) for (const key of mergeCurves(meta, page, history, r)) touched.add(key);
	});
	return touched;
}

const zoomReads = new WeakMap<RunPage, ZoomReads>();

/**
 * Show panel `id` (`view`, on `axis`) zoomed into `range`, or not zoomed (null): its plotted
 * runs' curves within the range are read at the page's cap, and drawn over the page's there
 * (D264). Panels zoomed alike within `ZOOM_WAIT_MS` share a read.
 */
export function showZoom(
	ws: Workspace,
	id: string,
	view: PanelView,
	axis: XAxis,
	range: XRange | null
) {
	const page = ws.page;
	const meta = ws.meta;
	if (!page.runs.length) return;
	let reads = zoomReads.get(page);
	if (!reads) {
		const signal = signalFor(page);
		const read = async (url: string, own: AbortSignal) => {
			const res = await fetch(url, { signal: AbortSignal.any([signal, own]) });
			if (!res.ok) throw new Error(`Could not read a zoomed range (${res.status})`);
			return res;
		};
		// A run's page and evals compare read each run's history; the project's pages its
		// workspace (D268).
		const source = page.historyOf
			? historyRead(meta, page, async (path, own) =>
					decodeWorkspace(await (await read(path, own)).arrayBuffer(), page.query)
				)
			: curvesRead(meta, page, async (params, own) => {
					const res = await read(`${projectUrl(meta.entity, meta.project)}/curves?${params}`, own);
					return decodeWorkspace(await res.arrayBuffer(), page.query);
				});
		reads = new ZoomReads(page, source, (panel, curves) => {
			if (curves) ws.zoomed.set(panel, curves);
			else ws.zoomed.delete(panel);
		});
		zoomReads.set(page, reads);
	}
	const rows = ws.lines.flatMap((line) => line.rows);
	const req = range
		? zoomRequest(meta, page, view, axis, range, rows, (r, a, x) => ws.ownXAt(r, view.stream, a, x))
		: null;
	reads.show(id, req);
}
