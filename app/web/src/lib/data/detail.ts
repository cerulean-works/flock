import { SvelteMap } from 'svelte/reactivity';
import { Series, slotOf } from '#lib/chart/series.ts';
import type { XAxis } from '#lib/chart/axes.ts';
import type { ProjectMeta, RunPage, WorkspaceData } from '#lib/types.ts';
import type { PanelView, Workspace, XRange } from '#lib/workspace/workspace.svelte.ts';
import { projectUrl } from './cache.ts';
import { decodeWorkspace } from './snapshot.ts';

/** Points per series a panel is read at once the page is in (D250): about a chart's width. */
export const REFINED_POINTS = 500;
/** Most points per series of a zoomed panel's read, whatever its width. */
const ZOOM_POINTS = 4000;
/** How long a zoom has to hold before its range is read, so a drag doesn't read each step. */
const ZOOM_WAIT_MS = 200;

/** A zoomed panel's curves, of the points within its range only (D249). */
export interface ZoomCurves {
	/** The axis and range zoomed into, as the panel holds them. */
	axis: string;
	zoom: XRange;
	/** The range read, on the curves' own x (`_step`, or `_runtime` for system metrics). */
	from: number;
	to: number;
	/** By page slot (`slotOf`). */
	series: Map<number, Series>;
}

/**
 * More detail than the page was read with, read once it's shown (D249, D250):
 *
 * - a zoomed panel's runs, for the range it shows, at about its width in pixels;
 * - the pinned run (or the only one shown), at every point;
 * - every panel's plotted runs at `REFINED_POINTS`, when the page's budget sampled them
 *   coarser: panels on screen first, then the rest, two at a time.
 *
 * The last two replace the page's series in place (only ever with finer ones), as live updates
 * do; a zoom's curves are kept apart, by panel, and drawn over the page's in its range.
 */
export class CurveDetail {
	readonly zoomed = new SvelteMap<string, ZoomCurves>();
	#ws: Workspace;
	#meta: ProjectMeta;
	#page: RunPage;
	#controller = new AbortController();
	/** Runs read at every point, by id. */
	#full = new Set<string>();
	/** Per panel id, the runs refined or being refined in it, by id. */
	#refined = new Map<string, Set<string>>();
	/** Refinements waiting, on-screen panels first; `#running` of them at a time. */
	#queue: PanelView[] = [];
	#running = 0;
	#zoomTimers = new Map<string, ReturnType<typeof setTimeout>>();
	#zoomReads = new Map<string, AbortController>();
	/** The page's own curves are all in (pending and system ones, D238, D241). */
	#ready = false;

	constructor(ws: Workspace, meta: ProjectMeta, page: RunPage) {
		this.#ws = ws;
		this.#meta = meta;
		this.#page = page;
	}

	stop() {
		this.#controller.abort();
		for (const t of this.#zoomTimers.values()) clearTimeout(t);
		for (const c of this.#zoomReads.values()) c.abort();
		this.#queue = [];
	}

	/** The page's own curves are in: refine the panels asked for so far, then every other one. */
	ready() {
		this.#ready = true;
		this.#pump();
		this.#background();
	}

	// ------------------------------------------------------------------------------- reading

	async #read(params: Record<string, string>, signal: AbortSignal): Promise<WorkspaceData | null> {
		const search = new URLSearchParams(params);
		const url = `${projectUrl(this.#meta.entity, this.#meta.project)}/curves?${search}`;
		const res = await fetch(url, { signal });
		if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
		const buf = await res.arrayBuffer();
		return signal.aborted ? null : decodeWorkspace(buf, this.#page.query);
	}

	/** Put finer series of `fetched` in the page, and repaint the panels of what changed. */
	#merge(fetched: WorkspaceData) {
		const touched = mergeFiner(this.#meta, this.#page, fetched);
		const versions = this.#ws.metricVersion;
		for (const key of touched) versions.set(key, (versions.get(key) ?? 0) + 1);
	}

	#failed(what: string, err: unknown) {
		if (!this.#controller.signal.aborted) console.error(`Reading ${what} failed`, err);
	}

	// ---------------------------------------------------------------------- one run, in full

	/** Read run `id` at every point, once: what a run focused on alone shows (D249). */
	readAll(id: string) {
		if (this.#full.has(id) || !this.#page.runs.some((r) => r.id === id)) return;
		this.#full.add(id);
		const signal = this.#controller.signal;
		const reads: Record<string, string>[] = [{ runs: id, points: '0' }];
		if (this.#meta.metrics.some((m) => m.stream === 'system'))
			reads.push({ runs: id, history: 'false', system: 'true', system_points: '0' });
		void (async () => {
			for (const params of reads) {
				const fetched = await this.#read(params, signal);
				if (!fetched) return;
				this.#merge(fetched);
			}
		})().catch((err: unknown) => {
			this.#full.delete(id);
			this.#failed(`every point of ${id}`, err);
		});
	}

	// ------------------------------------------------------------------------ refined panels

	/** Whether the page's budget sampled `view`'s stream coarser than `REFINED_POINTS`. */
	#coarse(view: PanelView) {
		const page = this.#page;
		const cap = view.stream === 'system' ? page.systemPoints : page.points;
		return !!cap && cap < REFINED_POINTS;
	}

	/**
	 * The runs the charts plot, by id: the page's runs, filtered as it is, without those hidden
	 * (D250). Only these are refined; showing another refines it then.
	 */
	#plotted(): string[] {
		const runs = this.#page.runs;
		return this.#ws.lines.flatMap((line) => line.rows.map((row) => runs[row].id));
	}

	/** The plotted runs `view` hasn't refined yet, if it's sampled coarser than it can be. */
	#unrefined(view: PanelView): string[] {
		if (!this.#coarse(view)) return [];
		const done = this.#refined.get(view.id);
		return this.#plotted().filter((id) => !done?.has(id));
	}

	/** Refine `view` before the panels queued in the background: it's on screen. */
	refine(view: PanelView) {
		if (!this.#unrefined(view).length) return;
		this.#queue = [view, ...this.#queue.filter((v) => v.id !== view.id)];
		this.#pump();
	}

	/** The charts plot other runs: refine those too, in every panel (after those on screen). */
	plottedChanged() {
		if (this.#ready) this.#background();
	}

	/** Queue every panel with plotted runs not refined yet, after those on screen. */
	#background() {
		const queued = new Set(this.#queue.map((v) => v.id));
		for (const view of this.#ws.panels) {
			if (!queued.has(view.id) && this.#unrefined(view).length) this.#queue.push(view);
		}
		this.#pump();
	}

	#pump() {
		// Two at a time: on-screen panels don't wait long behind one slow read.
		while (this.#ready && this.#running < 2 && this.#queue.length) {
			const view = this.#queue.shift()!;
			const runs = this.#unrefined(view);
			if (!runs.length) continue;
			let done = this.#refined.get(view.id);
			if (!done) this.#refined.set(view.id, (done = new Set()));
			for (const id of runs) done.add(id);
			this.#running++;
			void this.#refineNow(view, runs)
				.catch((err: unknown) => {
					for (const id of runs) done.delete(id); // asked again next time it's on screen
					this.#failed(`${view.id} in more detail`, err);
				})
				.finally(() => {
					this.#running--;
					this.#pump();
				});
		}
	}

	async #refineNow(view: PanelView, runs: string[]) {
		const keys = view.metrics.map((m) => this.#meta.metrics[m].key);
		if (!keys.length || !runs.length) return;
		const params: Record<string, string> = { runs: runs.join(','), keys: keys.join(',') };
		if (view.stream === 'system')
			Object.assign(params, {
				history: 'false',
				system: 'true',
				system_points: String(REFINED_POINTS)
			});
		else params.points = String(REFINED_POINTS);
		const fetched = await this.#read(params, this.#controller.signal);
		if (fetched) this.#merge(fetched);
	}

	// -------------------------------------------------------------------------------- zooms

	/**
	 * Read `view`'s curves within its zoom at about `px` points, once the zoom holds (D249); a
	 * null zoom drops them. Run rows are the ones it draws (`rows`).
	 */
	zoom(view: PanelView, axis: XAxis, zoom: XRange | null, rows: readonly number[], px: number) {
		clearTimeout(this.#zoomTimers.get(view.id));
		this.#zoomReads.get(view.id)?.abort();
		if (!zoom) {
			this.zoomed.delete(view.id);
			return;
		}
		const have = this.zoomed.get(view.id);
		if (have?.axis === axis.id && have.zoom[0] === zoom[0] && have.zoom[1] === zoom[1]) return;
		const range = this.#curveRange(view, axis, zoom, rows);
		if (!range || !rows.length) return;
		this.#zoomTimers.set(
			view.id,
			setTimeout(() => this.#zoomNow(view, axis, zoom, range, rows, px), ZOOM_WAIT_MS)
		);
	}

	/**
	 * A zoom on `axis` as a range of the curves' own x, over every run drawn: a step metric or
	 * a time axis maps to different steps per run. Null where it can't be mapped.
	 */
	#curveRange(
		view: PanelView,
		axis: XAxis,
		[a, b]: XRange,
		rows: readonly number[]
	): [number, number] | null {
		if (!axis.map) return [a, b];
		if (view.stream === 'system') return null; // wall times of system metrics: not mapped back
		let from = Infinity;
		let to = -Infinity;
		for (const row of rows) {
			for (const x of [a, b]) {
				const step = this.#ws.historyStepAt(row, axis, x);
				if (Number.isNaN(step)) continue;
				from = Math.min(from, step);
				to = Math.max(to, step);
			}
		}
		// Each end widened to the step around it, so the edges are covered.
		return Number.isFinite(from) ? [Math.floor(from) - 1, Math.ceil(to) + 1] : null;
	}

	async #zoomNow(
		view: PanelView,
		axis: XAxis,
		zoom: XRange,
		[from, to]: [number, number],
		rows: readonly number[],
		px: number
	) {
		const controller = new AbortController();
		this.#zoomReads.set(view.id, controller);
		const page = this.#page;
		const keys = view.metrics.map((m) => this.#meta.metrics[m].key);
		const points = String(Math.max(32, Math.min(ZOOM_POINTS, Math.round(px))));
		const params: Record<string, string> = {
			runs: rows.map((r) => page.runs[r].id).join(','),
			keys: keys.join(','),
			x_min: String(from),
			x_max: String(to)
		};
		if (view.stream === 'system')
			Object.assign(params, { history: 'false', system: 'true', system_points: points });
		else params.points = points;
		try {
			const fetched = await this.#read(params, controller.signal);
			if (!fetched || this.#controller.signal.aborted) return;
			const series = new Map<number, Series>();
			const from_ = fetched.page;
			const rowOf = new Map(page.runs.map((r, i) => [r.id, i]));
			const metricOf = new Map(this.#meta.metrics.map((m, i) => [`${m.stream}:${m.key}`, i]));
			from_.runs.forEach((run, fr) => {
				const r = rowOf.get(run.id);
				if (r === undefined) return;
				fetched.meta.metrics.forEach((m, fm) => {
					const s = from_.series[slotOf(from_.metricCount, fr, fm)];
					const at = metricOf.get(`${m.stream}:${m.key}`);
					if (s?.n && at !== undefined) series.set(slotOf(page.metricCount, r, at), s);
				});
			});
			this.zoomed.set(view.id, { axis: axis.id, zoom, from, to, series });
		} catch (err) {
			if (!controller.signal.aborted) this.#failed(`${view.id} zoomed in`, err);
		}
	}
}

/**
 * Like `mergeCurves`, but a fetched series only replaces one with fewer points: a run read at
 * every point keeps them when its panel is refined later. Live points logged after the fetched
 * ones are kept. Returns the keys of the metrics that changed.
 */
export function mergeFiner(meta: ProjectMeta, page: RunPage, fetched: WorkspaceData): Set<string> {
	const from = fetched.page;
	const touched = new Set<string>();
	const rows = new Map(page.runs.map((r, i) => [r.id, i]));
	const metric = new Map(meta.metrics.map((m, i) => [`${m.stream}:${m.key}`, i]));
	from.runs.forEach((run, fr) => {
		const r = rows.get(run.id);
		if (r === undefined) return;
		fetched.meta.metrics.forEach((fm, k) => {
			const s = from.series[slotOf(from.metricCount, fr, k)];
			const m = metric.get(`${fm.stream}:${fm.key}`);
			if (!s?.n || m === undefined) return;
			const slot = slotOf(page.metricCount, r, m);
			const had = page.series[slot];
			if (had && pointsUpTo(had, s.lastStep) >= s.n) return;
			if (had?.n) s.append(had.x, had.y);
			page.series[slot] = s;
			touched.add(meta.metrics[m].key);
		});
	});
	return touched;
}

/** How many of `s`'s points are at or before `step`: those a fetched line ending there covers. */
function pointsUpTo(s: Series, step: number): number {
	let count = 0;
	while (count < s.n && s.stepAt(count) <= step) count++;
	return count;
}

/**
 * `base` with the points of `part` (read for the x range `from`..`to`) in place of its own
 * there: what a zoomed panel draws. Memoised until either changes.
 */
export function withZoomed(base: Series | null, part: Series, from: number, to: number): Series {
	const hit = composed.get(part);
	if (hit && hit.base === base && hit.version === (base?.version ?? 0)) return hit.out;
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
	const enveloped = !!baseEnv || !!partEnv;
	const lo = enveloped ? new Float32Array(n) : null;
	const hi = enveloped ? new Float32Array(n) : null;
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
