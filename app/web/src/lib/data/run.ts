import { AxisCurve, noAxes } from '#lib/chart/axes.ts';
import type { Series } from '#lib/chart/series.ts';
import type { RunDetail, RunQuery, WorkspaceData } from '#lib/types.ts';
import { columnDef, decodeWorkspace, hiddenMetrics, metricSections } from './snapshot.ts';

/** Metrics in plot order, without wandb's bookkeeping (`_step`, `_runtime`, ...). */
const plotted = (keys: Iterable<string>) => [...keys].filter((k) => !k.startsWith('_')).sort();

const RUN_QUERY: RunQuery = {
	page: 1,
	sort: 'created_at',
	order: 'desc',
	size: 1,
	search: '',
	filters: []
};

/** Read one run's FLK2 curves by metric name. Series keep their views into the snapshot. */
export function decodeRunCurves(buffer: ArrayBuffer | null) {
	const series = new Map<string, Series>();
	const snapshot = buffer && decodeWorkspace(buffer, RUN_QUERY);
	if (snapshot)
		snapshot.meta.metrics.forEach((metric, i) => {
			const curve = snapshot.page.series[i];
			if (curve?.n) series.set(metric.key, curve);
		});
	const axes = snapshot?.page.axes[0] ?? noAxes();
	// System curves arrive after the page. Live events can extend this mapping immediately.
	if (!axes.system.has('_timestamp')) axes.system.set('_timestamp', new AxisCurve());
	return { series, axes, lines: snapshot?.page.runs[0]?.lines };
}

/** The run's system metrics are named by its detail, then read when their panels open. */
const systemKeysOf = (run: RunDetail) => plotted(run.system_keys ?? []);

/** Sample each single-run curve at this resolution, including deferred reads. */
export const RUN_POINTS = 2000;
/** Points per curve on evals compare: two runs' panels. */
export const PAIR_POINTS = 1500;

export function pairCurveParams(a: RunDetail, b: RunDetail) {
	const params = new URLSearchParams({ max_points: String(PAIR_POINTS) });
	const axes = new Set(
		[...(a.metric_defs ?? []), ...(b.metric_defs ?? [])].flatMap((d) => (d.step ? [d.step] : []))
	);
	for (const axis of axes) params.append('axis', axis);
	return params;
}

/** The run's attributes its dialogs edit, as the workspace's (text) columns. */
const EDITABLE = [
	['tags', 'json'],
	['group', 'str'],
	['job_type', 'str'],
	['notes', 'str']
] as const;

/**
 * One run as a workspace of one: its panels then work exactly as the project's do (plots,
 * full screen, tooltips), and the live stream keeps them current from the run's line
 * counts. It has no table; its only columns are what the run's dialogs edit.
 *
 * Its system metrics are named, from the run, but their curves aren't here: the System section
 * starts folded, and its panels read them from the run's history once shown (D269).
 */
export function runWorkspace(
	run: RunDetail,
	buffer: ArrayBuffer | null,
	now: number
): WorkspaceData {
	const history = decodeRunCurves(buffer);
	const deferred = buffer === null;
	const keys = deferred ? plotted(run.history_keys ?? []) : [...history.series.keys()];
	const systemKeys = systemKeysOf(run);
	const defs = run.metric_defs ?? [];
	if (deferred) {
		// Live points can arrive before the first visible panel reads its historical mappings.
		for (const key of [
			'_runtime',
			'_timestamp',
			...defs.flatMap((d) => (d.step ? [d.step] : []))
		]) {
			history.axes.history.set(key, new AxisCurve());
		}
	}
	const { metrics, panels, sections } = metricSections(
		keys,
		systemKeys,
		hiddenMetrics(keys, [defs])
	);
	return {
		meta: {
			entity: run.entity,
			project: run.project,
			pageSize: 1,
			now,
			columns: EDITABLE.map(([key, kind]) => columnDef(key, kind)),
			groups: [],
			metrics,
			panels,
			sections
		},
		page: {
			query: { ...RUN_QUERY },
			total: 1,
			projectTotal: 1,
			active: 0,
			runs: [
				{
					id: run.id,
					name: run.display_name || run.id,
					state: run.state,
					ordinal: 0,
					lines: history.lines ?? run.history_line_count,
					systemLines: run.system_line_count,
					defs
				}
			],
			metricCount: metrics.length,
			historyPending: deferred,
			points: RUN_POINTS,
			systemPoints: RUN_POINTS,
			systemPending: systemKeys.length > 0,
			historyOf: [{ entity: run.entity, project: run.project }],
			num: EDITABLE.map(() => null),
			text: EDITABLE.map(([key]) => [run[key]]),
			series: [...keys.map((k) => history.series.get(k) ?? null), ...systemKeys.map(() => null)],
			axes: [history.axes]
		}
	};
}

/** Nested config or summary values as dotted keys: `optimizer.lr`. Lists stay whole. */
export function flatten(value: Record<string, unknown>, prefix = ''): [string, unknown][] {
	return Object.entries(value).flatMap(([k, v]) =>
		v && typeof v === 'object' && !Array.isArray(v) && !('_type' in v) && Object.keys(v).length
			? flatten(v as Record<string, unknown>, `${prefix}${k}.`)
			: [[`${prefix}${k}`, v] as [string, unknown]]
	);
}

/** One side of a pair: the run and its logged metrics' curves. */
export interface PairSide {
	run: RunDetail;
	history: ArrayBuffer | null;
}

/**
 * Two runs, from any projects, as a workspace of two (the compare page's charts): A on row 0, B
 * on row 1, charting only the metrics both logged, so every panel has the two lines. The logged
 * curves are all here; the system ones are read from each run's history once shown, as on a
 * run's page (D269). `only` lists the metrics one run
 * logged and the other didn't, to name below the charts.
 */
export function pairWorkspace(
	a: PairSide,
	b: PairSide,
	now: number
): { data: WorkspaceData; only: { a: string[]; b: string[] } } {
	const histories = [decodeRunCurves(a.history), decodeRunCurves(b.history)];
	const [first, second] = histories.map((h) => h.series);
	const keys = [...first.keys()].filter((key) => second.has(key));
	const theirSystem = new Set(systemKeysOf(b.run));
	const systemKeys = systemKeysOf(a.run).filter((k) => theirSystem.has(k));
	const defsA = a.run.metric_defs ?? [];
	const defsB = b.run.metric_defs ?? [];
	const { metrics, panels, sections } = metricSections(
		keys,
		systemKeys,
		hiddenMetrics(keys, [defsA, defsB])
	);
	const sides = [a, b];
	return {
		only: {
			a: [...first.keys()].filter((k) => !second.has(k)),
			b: [...second.keys()].filter((k) => !first.has(k))
		},
		data: {
			meta: {
				// A scope of its own: the plot settings set here (the x axis, smoothing) are kept
				// for every comparison, and neither project's own layout is touched. Nothing is
				// read through it: curves are read from each run's history (`historyOf`).
				entity: a.run.entity,
				project: '~compare',
				pageSize: 2,
				now,
				columns: [],
				groups: [],
				metrics,
				panels,
				sections
			},
			page: {
				query: { page: 1, sort: 'created_at', order: 'desc', size: 2, search: '', filters: [] },
				total: 2,
				projectTotal: 2,
				active: 0,
				runs: sides.map((s, i) => ({
					id: s.run.id,
					name: `${i ? 'B' : 'A'} · ${s.run.display_name || s.run.id}`,
					state: s.run.state,
					ordinal: i,
					lines: histories[i].lines ?? s.run.history_line_count,
					systemLines: s.run.system_line_count,
					defs: s.run.metric_defs ?? []
				})),
				metricCount: metrics.length,
				points: PAIR_POINTS,
				systemPoints: PAIR_POINTS,
				systemPending: systemKeys.length > 0,
				historyOf: sides.map((s) => ({ entity: s.run.entity, project: s.run.project })),
				num: [],
				text: [],
				series: histories.flatMap((h) => [
					...keys.map((k) => h.series.get(k)!),
					...systemKeys.map(() => null)
				]),
				axes: histories.map((h) => h.axes)
			}
		}
	};
}
