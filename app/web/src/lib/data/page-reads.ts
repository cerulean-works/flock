import type { XAxis } from '#lib/chart/axes.ts';
import type { MetricStream, ProjectMeta, RunPage, WorkspaceData } from '#lib/types.ts';
import type { PanelView, Workspace, XRange } from '#lib/workspace/workspace.svelte.ts';
import { projectUrl } from './cache.ts';
import { mergeCurves } from './pending.ts';
import { decodeWorkspace } from './snapshot.ts';
import { curvesRead, historyRead, ZoomReads, zoomRequest } from './zoom-reads.ts';

const sessions = new WeakMap<RunPage, AbortController>();
const completed = new WeakMap<RunPage, Set<number>>();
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

/** Coalesce panels becoming visible in the same frame; remember empty series as well. */
export function showCurves(ws: Workspace, metrics: readonly number[]) {
	const page = ws.page;
	const meta = ws.meta;
	if (!page.layout || !page.runs.length) return;
	let done = completed.get(page);
	if (!done) completed.set(page, (done = new Set()));
	let queue = curveQueue.get(page);
	if (!queue)
		curveQueue.set(page, (queue = { pending: new Set(), reading: new Set(), scheduled: false }));
	for (const m of metrics) if (!done.has(m) && !queue.reading.has(m)) queue.pending.add(m);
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
		for (const m of batch) state.reading.add(m);
		for (const stream of ['history', 'system'] as const) {
			const indices = batch.filter((m) => meta.metrics[m].stream === stream);
			if (!indices.length) continue;
			void readCurves(meta, page, stream, indices, signal)
				.then((fetched) => {
					if (signal.aborted) return;
					const keys = mergeCurves(meta, page, fetched);
					for (const m of indices) loaded.add(m);
					for (const key of keys) ws.metricVersion.set(key, (ws.metricVersion.get(key) ?? 0) + 1);
				})
				.catch((err) => {
					if (!signal.aborted) console.error('Reading panel curves failed', err);
				})
				.finally(() => {
					for (const m of indices) state.reading.delete(m);
				});
		}
	});
}

async function readCurves(
	meta: ProjectMeta,
	page: RunPage,
	stream: MetricStream,
	indices: number[],
	signal: AbortSignal
) {
	const params = new URLSearchParams({ runs: page.runs.map((r) => r.id).join(',') });
	if (stream === 'system') {
		params.set('system', 'true');
		params.set('history', 'false');
		if (page.systemPoints) params.set('system_points', String(page.systemPoints));
	} else if (page.points) params.set('points', String(page.points));
	for (const i of indices) params.append('keys', meta.metrics[i].key);
	const res = await fetch(`${projectUrl(meta.entity, meta.project)}/curves?${params}`, { signal });
	if (!res.ok) throw new Error(`Could not read curves (${res.status})`);
	return decodeWorkspace(await res.arrayBuffer(), page.query);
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
			? historyRead(meta, page, async (path, own) => (await read(path, own)).json())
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
