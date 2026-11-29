import { slotOf } from '#lib/chart/series.ts';
import type { ProjectMeta, RunPage, WorkspaceData } from '#lib/types.ts';
import type { Workspace } from '#lib/workspace/workspace.svelte.ts';
import { projectUrl } from './cache.ts';
import { decodeWorkspace } from './snapshot.ts';

/**
 * The curves a page was read without, read once it's shown and added to it in place, as live
 * updates are: first the logged metrics of the runs a server-rendered page left out (D238,
 * D239), then, once those are in, every run's system metrics, which no snapshot carries (D241).
 * Curves are matched by run ID and metric key, and each metric that got some is bumped once, so
 * only its panels repaint. Points a run logged live before its curves arrived stay, after the
 * fetched ones. `done` is called once they're all in. Returns a function that drops answers
 * still on their way.
 */
export function fillPendingCurves(
	ws: Workspace,
	meta: ProjectMeta,
	page: RunPage,
	done?: () => void
): () => void {
	const controller = new AbortController();
	const read = async (params: Record<string, string>) => {
		const search = new URLSearchParams(params);
		const res = await fetch(`${projectUrl(meta.entity, meta.project)}/curves?${search}`, {
			signal: controller.signal
		});
		if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
		const fetched = decodeWorkspace(await res.arrayBuffer(), page.query);
		if (controller.signal.aborted) return false;
		const touched = mergeCurves(meta, page, fetched);
		for (const key of touched) ws.metricVersion.set(key, (ws.metricVersion.get(key) ?? 0) + 1);
		ws.tableVersion += 1;
		return true;
	};
	void (async () => {
		const ids = page.pending;
		if (ids?.length && page.points) {
			if (!(await read({ runs: ids.join(','), points: String(page.points) }))) return;
			page.pending = [];
		}
		if (page.systemPending && page.runs.length) {
			const runs = page.runs.map((r) => r.id).join(',');
			if (!(await read({ runs, system: 'true', history: 'false' }))) return;
			page.systemPending = false;
		}
		done?.();
	})().catch((err: unknown) => {
		// The page keeps the curves it has; shown again, it asks again.
		if (!controller.signal.aborted) console.error('Reading the rest of the curves failed', err);
	});
	return () => controller.abort();
}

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
