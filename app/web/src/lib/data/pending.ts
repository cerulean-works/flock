import { AxisCurve } from '#lib/chart/axes.ts';
import { slotOf, type Series } from '#lib/chart/series.ts';
import type { MetricStream, ProjectMeta, RunPage, WorkspaceData } from '#lib/types.ts';

/** Put a curve read in a slot, the live points that came first after it (later x only). */
function placeSeries(page: RunPage, slot: number, read: Series) {
	const live = page.series[slot];
	if (live?.n) read.append(live.x, live.y);
	page.series[slot] = read;
}

/** The same for an x-axis mapping of row `r`'s `stream`. */
function placeAxis(page: RunPage, r: number, stream: MetricStream, key: string, curve: AxisCurve) {
	const axes = page.axes[r]?.[stream];
	if (!axes) return;
	const live = axes.get(key);
	// Filled in place (its version bumps), unless live points came first.
	if (live && !live.n) live.append(curve.x, curve.y);
	else {
		if (live) curve.append(live.x, live.y);
		axes.set(key, curve);
	}
}

/**
 * Add the curves and x-axis mappings of `fetched` (runs of `page`, decoded on their own) to
 * `page`. Returns the keys of the metrics and axes that got any.
 */
export function mergeCurves(
	meta: ProjectMeta,
	page: RunPage,
	fetched: WorkspaceData,
	targetRow?: number
): Set<string> {
	const from = fetched.page;
	const touched = new Set<string>();
	const rows = new Map(page.runs.map((r, i) => [r.id, i]));
	const metric = new Map(meta.metrics.map((m, i) => [`${m.stream}:${m.key}`, i]));
	// The decoded metrics are in slot order: logged, then system.
	const fromMeta = fetched.meta.metrics.map((m) => `${m.stream}:${m.key}`);
	from.runs.forEach((run, fr) => {
		const r = targetRow ?? rows.get(run.id);
		if (r === undefined) return;
		fromMeta.forEach((id, fm) => {
			const s = from.series[slotOf(from.metricCount, fr, fm)];
			const m = metric.get(id);
			if (!s?.n || m === undefined) return;
			placeSeries(page, slotOf(page.metricCount, r, m), s);
			touched.add(meta.metrics[m].key);
		});
		if (!page.axes[r]) return;
		for (const stream of ['history', 'system'] as const) {
			for (const [key, curve] of from.axes[fr][stream]) {
				if (!curve.n) continue;
				placeAxis(page, r, stream, key, curve);
				touched.add(key);
			}
		}
	});
	return touched;
}
