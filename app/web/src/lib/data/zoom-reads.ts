import { Series, slotOf } from '#lib/chart/series.ts';
import type { XAxis } from '#lib/chart/axes.ts';
import type { MetricStream, ProjectMeta, RunHistory, RunPage, WorkspaceData } from '#lib/types.ts';
import { projectUrl } from './cache.ts';
import { toSeries } from './run.ts';

/** How long a zoom has to hold before its range is read, so typing a range reads it once. */
export const ZOOM_WAIT_MS = 200;
/**
 * A range spanning more than this share of what the page's curves span gets too little more
 * detail to be worth a read (D267): the page's points are drawn.
 */
export const WIDE_SHARE = 0.5;

/** A zoomed panel's curves: the points within its range, sampled at the page's cap (D264). */
export interface ZoomCurves {
	/** The page and x axis they were read for: drawn only while the panel still shows both. */
	page: RunPage;
	axis: string;
	/** By page slot (`slotOf`). */
	series: Map<number, Series>;
}

/** What a panel's zoom reads: its plotted runs' metrics, within a range of their own x. */
export interface ZoomRequest {
	/** Requests that can share one read: same stream, range, cap and runs. */
	group: string;
	/** This panel's request: its group and its metrics. */
	key: string;
	stream: MetricStream;
	runs: string[];
	keys: string[];
	/** The range on the curves' own x (`_step`, or `_runtime` for system metrics). */
	from: number;
	to: number;
	/** The page's cap for the stream: a narrower range gets more of its points. */
	points: number | null;
	axis: string;
}

/**
 * What showing `range` on `axis` reads for a panel of `metrics` in `stream`, plotting the
 * page's runs `rows`; null when there is nothing to read. A range on a step metric or a
 * time axis is mapped back to the curves' own x (`_step`, or `_runtime` for system metrics)
 * with `ownXAt`, over every run drawn: each run maps it to its own. Null too when the read
 * wouldn't add detail (D267): the page has these curves at every point, or the range spans
 * more than `WIDE_SHARE` of them.
 */
export function zoomRequest(
	meta: ProjectMeta,
	page: RunPage,
	panel: { stream: MetricStream; metrics: readonly number[] },
	axis: XAxis,
	[a, b]: readonly [number, number],
	rows: readonly number[],
	ownXAt: (row: number, axis: XAxis, x: number) => number
): ZoomRequest | null {
	if (!rows.length || !panel.metrics.length) return null;
	let from = a;
	let to = b;
	if (axis.map) {
		const mapped = (x: number, pick: (u: number, v: number) => number, start: number) => {
			if (!Number.isFinite(x)) return x;
			let out = start;
			for (const row of rows) {
				const own = ownXAt(row, axis, x);
				if (!Number.isNaN(own)) out = pick(out, own);
			}
			return out;
		};
		from = Math.floor(mapped(a, Math.min, Infinity));
		to = Math.ceil(mapped(b, Math.max, -Infinity));
		if (!(from <= to) || from === Infinity || to === -Infinity) return null;
	}
	let lo = Infinity;
	let hi = -Infinity;
	let sampled = false;
	for (const row of rows) {
		for (const m of panel.metrics) {
			const s = page.series[slotOf(page.metricCount, row, m)];
			if (!s?.n) continue;
			lo = Math.min(lo, s.firstStep);
			hi = Math.max(hi, s.lastStep);
			// A run's history read says it was sampled by the envelope it sends (D248).
			if (s.rows > s.n || s.envelope) sampled = true;
		}
	}
	const span = Math.min(to, hi) - Math.max(from, lo);
	if (!sampled || !(span >= 0) || span > WIDE_SHARE * (hi - lo)) return null;
	const runs = [...new Set(rows.map((r) => page.runs[r]?.id).filter((id) => id !== undefined))];
	const keys = panel.metrics.map((m) => meta.metrics[m].key);
	const points = (panel.stream === 'system' ? page.systemPoints : page.points) || null;
	const group = JSON.stringify([panel.stream, String(from), String(to), points, runs]);
	return {
		group,
		key: JSON.stringify([group, axis.id, keys]),
		stream: panel.stream,
		runs,
		keys,
		from,
		to,
		points,
		axis: axis.id
	};
}

/** The query of a range read of `keys` (D264): `/workspace/curves` with `x_min`, `x_max`. */
export function zoomParams(
	req: Pick<ZoomRequest, 'stream' | 'runs' | 'from' | 'to' | 'points'>,
	keys: Iterable<string>
): URLSearchParams {
	const params = new URLSearchParams({ runs: req.runs.join(',') });
	if (req.stream === 'system') {
		params.set('system', 'true');
		params.set('history', 'false');
		if (req.points) params.set('system_points', String(req.points));
	} else if (req.points) params.set('points', String(req.points));
	for (const key of keys) params.append('keys', key);
	if (Number.isFinite(req.from)) params.set('x_min', String(req.from));
	if (Number.isFinite(req.to)) params.set('x_max', String(req.to));
	return params;
}

/** Reads a request's range of `keys`: their curves by page slot (`slotOf`). */
export type ZoomRead = (
	req: ZoomRequest,
	keys: Iterable<string>,
	signal: AbortSignal
) => Promise<Map<number, Series>>;

/**
 * Range reads from the project's workspace (`/workspace/curves`, D264), fetched by `fetch`
 * (the query given): the project's Runs and group pages.
 */
export function curvesRead(
	meta: ProjectMeta,
	page: RunPage,
	fetch: (params: URLSearchParams, signal: AbortSignal) => Promise<WorkspaceData>
): ZoomRead {
	return async (req, keys, signal) =>
		bySlot(meta, page, await fetch(zoomParams(req, keys), signal));
}

/** The query of a range read of `keys` from one run's history (D268). */
export function historyParams(
	req: Pick<ZoomRequest, 'stream' | 'from' | 'to' | 'points'>,
	keys: Iterable<string>
): URLSearchParams {
	const params = new URLSearchParams({ stream: req.stream, keys: [...keys].join(',') });
	if (req.points) params.set('max_points', String(req.points));
	if (Number.isFinite(req.from)) params.set('x_min', String(req.from));
	if (Number.isFinite(req.to)) params.set('x_max', String(req.to));
	return params;
}

/**
 * Range reads from each run's own history (`GET .../runs/{run}/history`, D268), on a page whose
 * curves came from there (`RunPage.historyOf`): a run's page, and evals compare. `fetch` reads
 * the history at a path; each run is read once, however many rows it's on.
 */
export function historyRead(
	meta: ProjectMeta,
	page: RunPage,
	fetch: (path: string, signal: AbortSignal) => Promise<RunHistory>
): ZoomRead {
	const metricOf = new Map(meta.metrics.map((m, i) => [`${m.stream}:${m.key}`, i]));
	return async (req, keys, signal) => {
		const params = historyParams(req, keys);
		const wanted = new Set(req.runs);
		const reads = new Map<string, Promise<RunHistory>>();
		const rows: [number, Promise<RunHistory>][] = [];
		page.runs.forEach((run, r) => {
			const where = page.historyOf?.[r];
			if (!where || !wanted.has(run.id)) return;
			const path = `${projectUrl(where.entity, where.project)}/runs/${encodeURIComponent(run.id)}/history?${params}`;
			let read = reads.get(path);
			if (!read) reads.set(path, (read = fetch(path, signal)));
			rows.push([r, read]);
		});
		const series = new Map<number, Series>();
		for (const [r, read] of rows) {
			for (const [key, curve] of Object.entries((await read).series)) {
				const m = metricOf.get(`${req.stream}:${key}`);
				if (m !== undefined && curve.x.length)
					series.set(slotOf(page.metricCount, r, m), toSeries(curve));
			}
		}
		return series;
	};
}

interface Read {
	req: ZoomRequest;
	keys: Set<string>;
	/** The panels waiting for it, with the axis each draws on. */
	panels: Map<string, string>;
	timer: ReturnType<typeof setTimeout> | null;
	controller: AbortController;
}

/**
 * A page's zoom reads (D264). A panel shows a request (or null, when it isn't zoomed); once it
 * holds for `ZOOM_WAIT_MS` it is read, with those of panels zoomed alike in the meantime
 * (synced zooms read once), and the curves go to `sink`. A panel showing something else
 * leaves its read, which is aborted once no panel waits for it. A panel keeps its last
 * curves until the next ones are in, and loses them when it shows null.
 */
export class ZoomReads {
	#page: RunPage;
	#read: ZoomRead;
	#sink: (panel: string, curves: ZoomCurves | null) => void;
	/** Reads not sent yet, by group. */
	#open = new Map<string, Read>();
	/** Per panel, its request's key and the read it waits for (null once that is in). */
	#panels = new Map<string, { key: string; read: Read | null }>();
	#stopped = false;

	constructor(
		page: RunPage,
		read: ZoomRead,
		sink: (panel: string, curves: ZoomCurves | null) => void
	) {
		this.#page = page;
		this.#read = read;
		this.#sink = sink;
	}

	show(panel: string, req: ZoomRequest | null) {
		if (this.#stopped) return;
		const had = this.#panels.get(panel);
		if (had && req && had.key === req.key) return;
		if (had?.read) this.#leave(had.read, panel);
		if (!req) {
			this.#panels.delete(panel);
			this.#sink(panel, null);
			return;
		}
		let read = this.#open.get(req.group);
		if (!read) {
			const opened: Read = {
				req,
				keys: new Set(),
				panels: new Map(),
				timer: null,
				controller: new AbortController()
			};
			opened.timer = setTimeout(() => void this.#send(opened), ZOOM_WAIT_MS);
			this.#open.set(req.group, (read = opened));
		}
		for (const key of req.keys) read.keys.add(key);
		read.panels.set(panel, req.axis);
		this.#panels.set(panel, { key: req.key, read });
	}

	/** Abort every read: the page is gone. */
	stop() {
		this.#stopped = true;
		for (const { read } of this.#panels.values()) {
			if (read?.timer) clearTimeout(read.timer);
			read?.controller.abort();
		}
		this.#open.clear();
		this.#panels.clear();
	}

	#leave(read: Read, panel: string) {
		read.panels.delete(panel);
		if (read.panels.size) return;
		if (read.timer) clearTimeout(read.timer);
		read.controller.abort();
		if (this.#open.get(read.req.group) === read) this.#open.delete(read.req.group);
	}

	async #send(read: Read) {
		read.timer = null;
		if (this.#open.get(read.req.group) === read) this.#open.delete(read.req.group);
		const signal = read.controller.signal;
		try {
			const series = await this.#read(read.req, read.keys, signal);
			if (signal.aborted || this.#stopped) return;
			for (const [panel, axis] of read.panels) {
				const entry = this.#panels.get(panel);
				if (entry?.read !== read) continue;
				entry.read = null;
				this.#sink(panel, { page: this.#page, axis, series });
			}
		} catch (err) {
			if (!signal.aborted && !this.#stopped) console.error('Reading a zoomed range failed', err);
			// Asked again when the panel next shows it.
			for (const panel of read.panels.keys())
				if (this.#panels.get(panel)?.read === read) this.#panels.delete(panel);
		}
	}
}

/** The curves of `fetched`, by the slot of `page` they belong in. */
function bySlot(meta: ProjectMeta, page: RunPage, fetched: WorkspaceData): Map<number, Series> {
	const series = new Map<number, Series>();
	const from = fetched.page;
	const rowOf = new Map(page.runs.map((r, i) => [r.id, i]));
	const metricOf = new Map(meta.metrics.map((m, i) => [`${m.stream}:${m.key}`, i]));
	from.runs.forEach((run, fr) => {
		const r = rowOf.get(run.id);
		if (r === undefined) return;
		fetched.meta.metrics.forEach((m, fm) => {
			const s = from.series[slotOf(from.metricCount, fr, fm)];
			const at = metricOf.get(`${m.stream}:${m.key}`);
			if (s?.n && at !== undefined) series.set(slotOf(page.metricCount, r, at), s);
		});
	});
	return series;
}

/**
 * `base` with the points of `part`, read for a zoomed range, in place of its own over the
 * steps `part` spans: what a zoomed panel draws. Points logged live after `part` was read
 * stay, so the line keeps growing. Memoised until either changes.
 */
export function withZoomed(base: Series | null, part: Series): Series {
	const hit = composed.get(part);
	if (hit && hit.base === base && hit.version === (base?.version ?? 0)) return hit.out;
	const from = part.firstStep;
	const to = part.lastStep;
	const before: number[] = [];
	const after: number[] = [];
	if (base?.n) {
		const xs = base.x;
		for (let i = 0; i < base.n; i++) {
			if (xs[i] < from) before.push(i);
			else if (xs[i] > to) after.push(i);
		}
	}
	const n = before.length + part.n + after.length;
	const x = new Float64Array(n);
	const y = new Float32Array(n);
	const baseEnv = base?.envelope;
	const partEnv = part.envelope;
	const lo = baseEnv || partEnv ? new Float32Array(n) : null;
	const hi = lo ? new Float32Array(n) : null;
	let j = 0;
	const fromBase = (i: number) => {
		x[j] = base!.x[i];
		y[j] = base!.y[i];
		if (lo && hi) [lo[j], hi[j]] = baseEnv ? [baseEnv.lo[i], baseEnv.hi[i]] : [y[j], y[j]];
		j++;
	};
	before.forEach(fromBase);
	const px = part.x;
	const py = part.y;
	for (let i = 0; i < part.n; i++, j++) {
		x[j] = px[i];
		y[j] = py[i];
		if (lo && hi) [lo[j], hi[j]] = partEnv ? [partEnv.lo[i], partEnv.hi[i]] : [y[j], y[j]];
	}
	after.forEach(fromBase);
	const out = new Series(
		y,
		x,
		{ x0: 0, dx: 1, raw: Math.max(n, base?.rows ?? part.rows) },
		lo && hi ? { lo, hi } : null
	);
	composed.set(part, { base, version: base?.version ?? 0, out });
	return out;
}

const composed = new WeakMap<Series, { base: Series | null; version: number; out: Series }>();
