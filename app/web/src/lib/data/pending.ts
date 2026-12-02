import { slotOf } from '#lib/chart/series.ts';
import type { ProjectMeta, RunPage, WorkspaceData } from '#lib/types.ts';

/**
 * Add the curves and x-axis mappings of `fetched` (runs of `page`, decoded on their own) to
 * `page`. Returns the keys of the metrics and axes that got any.
 */
export function mergeCurves(meta: ProjectMeta, page: RunPage, fetched: WorkspaceData): Set<string> {
	const from = fetched.page;
	const touched = new Set<string>();
	const rows = new Map(page.runs.map((r, i) => [r.id, i]));
	const metric = new Map(meta.metrics.map((m, i) => [`${m.stream}:${m.key}`, i]));
	// The decoded metrics are in slot order: logged, then system.
	const fromMeta = fetched.meta.metrics.map((m) => `${m.stream}:${m.key}`);
	from.runs.forEach((run, fr) => {
		const r = rows.get(run.id);
		if (r === undefined) return;
		fromMeta.forEach((id, fm) => {
			const s = from.series[slotOf(from.metricCount, fr, fm)];
			const m = metric.get(id);
			if (!s?.n || m === undefined) return;
			const slot = slotOf(page.metricCount, r, m);
			const live = page.series[slot];
			if (live?.n) s.append(live.x, live.y);
			page.series[slot] = s;
			touched.add(meta.metrics[m].key);
		});
		const axes = page.axes[r];
		if (!axes) return;
		for (const stream of ['history', 'system'] as const) {
			for (const [key, curve] of from.axes[fr][stream]) {
				if (!curve.n) continue;
				const live = axes[stream].get(key);
				// Filled in place (its version bumps), unless live points came first.
				if (live && !live.n) live.append(curve.x, curve.y);
				else {
					if (live) curve.append(live.x, live.y);
					axes[stream].set(key, curve);
				}
				touched.add(key);
			}
		}
	});
	return touched;
}
