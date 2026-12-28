import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AxisCurve, noAxes } from '#lib/chart/axes.ts';
import { Series, slotOf } from '#lib/chart/series.ts';
import { columnDef, metricSections } from '#lib/data/snapshot.ts';
import type { MetricDefinition, ProjectMeta, RunInfo, RunPage } from '#lib/types.ts';
import { runActions } from './run-actions.ts';
import { NEWEST_SHOWN, SYSTEM_SECTION, Workspace } from './workspace.svelte.ts';

const steps = (n: number) => Float64Array.from({ length: n }, (_, i) => i);
const line = (n: number) => new Series(new Float32Array(n).fill(1), steps(n));

/**
 * A page of runs as the snapshot decodes it: per run its definitions, the metrics it logged
 * (10 points each, against `_step`) and its step-metric mappings.
 */
function workspace(
	runs: { defs: MetricDefinition[]; logged: string[]; axes?: Record<string, number> }[],
	columns: string[] = [],
	heldout: string[] = []
) {
	const keys = [...new Set(runs.flatMap((r) => r.logged))].sort();
	const { metrics, panels, sections } = metricSections(keys);
	const meta: ProjectMeta = {
		entity: 'flock',
		project: 'midterm-nanogpt',
		pageSize: 100,
		now: 0,
		columns: columns.map((key) => columnDef(key, 'num', heldout.includes(key))),
		groups: [],
		metrics,
		panels,
		sections
	};
	const M = metrics.length;
	const series: (Series | null)[] = new Array(runs.length * M).fill(null);
	runs.forEach((r, row) => {
		for (const key of r.logged) series[slotOf(M, row, keys.indexOf(key))] = line(10);
	});
	const page: RunPage = {
		query: { page: 1, sort: 'created_at', order: 'desc', size: 100, search: '', filters: [] },
		total: runs.length,
		projectTotal: runs.length,
		active: 0,
		runs: runs.map((r, i): RunInfo => ({
			id: `r${i}`,
			name: `r${i}`,
			state: 'finished',
			ordinal: i,
			lines: 10,
			systemLines: 0,
			defs: r.defs
		})),
		metricCount: M,
		num: [],
		text: [],
		series,
		axes: runs.map((r) => {
			const out = noAxes();
			// A step metric logged at 16 per `_step`, kept to its two ends.
			for (const [key, n] of Object.entries(r.axes ?? {}))
				out.history.set(key, new AxisCurve([0, n - 1], [16, 16 * n]));
			return out;
		})
	};
	return new Workspace(
		() => meta,
		() => page
	);
}

/** Page rows with a line in the panel of `key`, on the axis it plots on. */
function plotted(ws: Workspace, key: string) {
	const panel = ws.panels.findIndex((p) => p.id === key);
	const view = ws.panels[panel];
	const axis = ws.axisOf(view);
	return {
		axis: axis.id,
		rows: ws.visible.filter((row) => ws.lineSeries(row, view.metrics[0], axis)?.n)
	};
}

const HF: MetricDefinition[] = [
	{ key: 'train/global_step' },
	{ glob: '*', step: 'train/global_step' }
];

describe('panels of a page whose runs define different step metrics', () => {
	// The newest run (first on the page) is a Hugging Face run: its `*` glob names a step
	// metric for every key, including ones only the page's other runs logged.
	const ws = workspace([
		{
			defs: HF,
			logged: ['train/global_step', 'train/loss'],
			axes: { 'train/global_step': 10 }
		},
		{ defs: [], logged: ['accepted_alpha', 'accounted_step', 'memory/gpu0_peak_allocated_bytes'] },
		{ defs: [], logged: ['accepted_alpha', 'accounted_step', 'memory/gpu0_peak_allocated_bytes'] }
	]);

	it("plots a metric on the step metric of the runs that logged it, not another run's glob", () => {
		for (const key of ['accepted_alpha', 'accounted_step', 'memory/gpu0_peak_allocated_bytes'])
			expect(plotted(ws, key)).toEqual({ axis: '_step', rows: [1, 2] });
		expect(plotted(ws, 'train/loss')).toEqual({ axis: 'train/global_step', rows: [0] });
	});

	it('stays on _step when a run that logged the metric has no step metric to map it to', () => {
		const mixed = workspace([
			{ defs: HF, logged: ['train/global_step', 'loss'], axes: { 'train/global_step': 10 } },
			{ defs: [], logged: ['loss'] }
		]);
		expect(plotted(mixed, 'loss')).toEqual({ axis: '_step', rows: [0, 1] });
	});
});

describe('a metric logged where its step metric never was', () => {
	it('stays on _step rather than lose every line', () => {
		// `val/*` is plotted against `train/step`, which the run logged on rows 0-9 only; the
		// final evaluation logged `val/loss` on rows 10-12, past the mapping's end.
		const defs: MetricDefinition[] = [{ key: 'train/step' }, { glob: 'val/*', step: 'train/step' }];
		const ws = workspace([
			{ defs, logged: ['train/step', 'val/loss', 'val/loss_ema'], axes: { 'train/step': 10 } }
		]);
		const m = ws.metricOf('history', 'val/loss')!;
		ws.page.series[slotOf(ws.page.metricCount, 0, m)] = new Series(
			Float32Array.from([3, 2.9, 2.8]),
			Float64Array.from([10, 11, 12])
		);
		expect(plotted(ws, 'val/loss')).toEqual({ axis: '_step', rows: [0] });
		expect(plotted(ws, 'val/loss_ema')).toEqual({ axis: 'train/step', rows: [0] });
	});
});

describe('a cursor followed across x axes', () => {
	// `train/matrix_lr` on its step metric, `train/loss` on `_step`, as in a run's own panels.
	const defs: MetricDefinition[] = [
		{ key: 'train/global_step' },
		{ key: 'train/matrix_lr', step: 'train/global_step' }
	];
	const logged = ['train/global_step', 'train/loss', 'train/matrix_lr'];
	const ws = workspace([
		{ defs, logged, axes: { 'train/global_step': 10 } },
		{ defs, logged, axes: { 'train/global_step': 10 } }
	]);
	// The second run took twice the global steps per logged row: 0, 32, ..., 288.
	ws.page.axes[1].history.set('train/global_step', new AxisCurve([0, 9], [0, 288]));
	const axisOf = (key: string) => ws.axisOf(ws.panels.find((p) => p.id === key)!);
	const lr = axisOf('train/matrix_lr');
	const loss = axisOf('train/loss');

	it('goes through the history row each run logged there, at its own x on the other axis', () => {
		expect([lr.id, loss.id]).toEqual(['train/global_step', '_step']);
		// Hovering the step-metric panel at global step 80: row 4 of the first run, 2.5 of the
		// second; the `_step` panel reads them there.
		const rows = [0, 1].map((row) => ws.historyStepAt(row, lr, 80));
		expect(rows).toEqual([4, 2.5]);
		expect(rows.map((s, row) => ws.xAtHistoryStep(row, loss, s))).toEqual([4, 2.5]);
	});

	it('works the other way: a `_step` panel lights up the step-metric panels', () => {
		const rows = [0, 1].map((row) => ws.historyStepAt(row, loss, 4));
		expect(rows).toEqual([4, 4]);
		expect(rows.map((s, row) => ws.xAtHistoryStep(row, lr, s))).toEqual([80, 128]);
	});

	it('reads nothing for a run without the mapping, or past its ends', () => {
		// A panel set to `train/global_step` by hand, over a run that never logged it.
		const bare = workspace([{ defs, logged: ['train/loss', 'train/matrix_lr'] }]);
		expect(bare.historyStepAt(0, lr, 80)).toBeNaN();
		expect(bare.xAtHistoryStep(0, lr, 4)).toBeNaN();
		expect(ws.xAtHistoryStep(0, lr, 12)).toBeNaN();
	});
});

/** This browser's storage, kept in memory. */
function memoryStorage() {
	const items = new Map<string, string>();
	return {
		getItem: (k: string) => items.get(k) ?? null,
		setItem: (k: string, v: string) => void items.set(k, String(v)),
		removeItem: (k: string) => void items.delete(k),
		clear: () => items.clear()
	};
}

describe('what this browser keeps for a project', () => {
	beforeEach(() => vi.stubGlobal('localStorage', memoryStorage()));
	afterEach(() => vi.unstubAllGlobals());

	const runs = (n: number) => Array.from({ length: n }, () => ({ defs: [], logged: ['loss'] }));
	const LAYOUT = 'flock:panels:flock/midterm-nanogpt';
	const HIDDEN = 'flock:hidden:flock/midterm-nanogpt';

	it('moves some columns among themselves without shifting the others', () => {
		const keys = ['summary.a', 'summary.suites/x', 'summary.b', 'summary.suites/y'];
		const ws = workspace(runs(1), keys);
		const order = () => ws.arrangedColumns.map((i) => ws.meta.columns[i].key);

		// The Evals preset lists only its suites: y moved before x takes x's slot, and x y's.
		ws.moveColumn('summary', 1, 0, ['summary.suites/x', 'summary.suites/y']);
		expect(order()).toEqual(['summary.a', 'summary.suites/y', 'summary.b', 'summary.suites/x']);
	});

	it('hides held-out columns until the viewer shows them, and remembers that', () => {
		const keys = ['summary.a', 'summary.suites/heldout:bbh', 'summary.bbh_x/acc_raw'];
		const ws = workspace(runs(1), keys, keys.slice(1));
		const shown = () => ws.shownColumns.map((i) => ws.meta.columns[i].key);
		expect(shown()).toEqual(['summary.a']);

		ws.setColumnsHidden(['summary.suites/heldout:bbh'], false);
		expect(shown()).toEqual(['summary.a', 'summary.suites/heldout:bbh']);
		const again = workspace(runs(1), keys, keys.slice(1));
		again.restoreLayout();
		expect(again.hiddenColumns).toEqual(new Set(['summary.bbh_x/acc_raw']));

		ws.setColumnsHidden(['summary.suites/heldout:bbh'], true);
		expect(shown()).toEqual(['summary.a']);
		ws.showAllColumns();
		expect(shown()).toEqual(keys);
	});

	it('keeps the line plot settings and reads them back', () => {
		const ws = workspace(runs(2));
		ws.restoreLayout();
		expect(ws.smoothing).toEqual({ type: 'none', param: 0 });
		expect([ws.showOriginal, ws.ignoreOutliers, ws.xAxis, ws.defaultRows]).toEqual([
			true,
			false,
			'_step',
			12 // every row: sections scroll rather than page
		]);
		// A weight of 0 is kept as picked, not turned into no smoothing.
		ws.smoothing = { type: 'ema', param: 0 };
		expect(ws.smoothing).toEqual({ type: 'ema', param: 0 });
		ws.smoothing = { type: 'gaussian', param: 12 };
		ws.showOriginal = false;
		ws.ignoreOutliers = true;
		ws.xAxis = '_runtime';
		ws.defaultRows = 4;

		const next = workspace(runs(2));
		next.restoreLayout();
		expect(next.smoothing).toEqual({ type: 'gaussian', param: 12 });
		expect([next.showOriginal, next.ignoreOutliers, next.xAxis, next.defaultRows]).toEqual([
			false,
			true,
			'_runtime',
			4
		]);
	});

	it('reads a layout saved before the settings were kept, and an old smoothing weight', () => {
		localStorage.setItem(LAYOUT, JSON.stringify({ sections: [], order: {}, height: {} }));
		const ws = workspace(runs(1));
		ws.restoreLayout();
		expect(ws.smoothing).toEqual({ type: 'none', param: 0 });
		localStorage.setItem(LAYOUT, JSON.stringify({ settings: { smoothing: 0.8, rows: 99 } }));
		const old = workspace(runs(1));
		old.restoreLayout();
		expect(old.smoothing).toEqual({ type: 'ema', param: 0.8 });
		// An old weight of 0 loads as an EMA of 0, which draws unsmoothed.
		localStorage.setItem(LAYOUT, JSON.stringify({ settings: { smoothing: 0 } }));
		const zero = workspace(runs(1));
		zero.restoreLayout();
		expect(zero.smoothing).toEqual({ type: 'ema', param: 0 });
		expect(old.defaultRows).toBe(12);
	});

	it('plots only the newest runs of a project opened here for the first time', () => {
		const ws = workspace(runs(15));
		ws.restoreLayout();
		// Ordinals follow creation: r14 is the newest.
		expect(ws.visible.map((row) => ws.page.runs[row].id)).toEqual(
			Array.from({ length: NEWEST_SHOWN }, (_, i) => `r${i + 5}`)
		);
		expect(JSON.parse(localStorage.getItem(HIDDEN)!)).toEqual(['r0', 'r1', 'r2', 'r3', 'r4']);
	});

	it('keeps saved hidden runs as they are, even none', () => {
		localStorage.setItem(HIDDEN, '[]');
		const ws = workspace(runs(15));
		ws.restoreLayout();
		expect(ws.visible).toHaveLength(15);
	});

	it("leaves a run's own page alone", () => {
		const ws = workspace(runs(15));
		ws.restoreLayout({ hidden: false });
		expect(ws.visible).toHaveLength(15);
		expect(localStorage.getItem(HIDDEN)).toBeNull();
	});

	it('adds panels in a section of their own, first, and deletes them', () => {
		const ws = workspace([{ defs: [], logged: ['train/loss', 'val/loss'] }]);
		ws.restoreLayout();
		const id = ws.addPanel({ metrics: ['train/loss', 'val/loss'], log: true });
		expect(id.startsWith('custom:')).toBe(true);
		const panel = ws.findPanel(id);
		expect(ws.isCustom(panel)).toBe(true);
		expect(ws.sections[0]).toEqual({ key: 'Custom panels', panels: [panel] });
		const view = ws.panels[panel];
		expect(view.metrics.map((m) => ws.meta.metrics[m].key)).toEqual(['train/loss', 'val/loss']);
		expect(view.config.log).toBe(true);

		// Kept in this browser with the layout.
		const next = workspace([{ defs: [], logged: ['train/loss', 'val/loss'] }]);
		next.restoreLayout();
		expect(next.panels[next.findPanel(id)].title).toBe(view.title);

		// Edited like any panel, but never left without metrics.
		ws.setPanelConfig(panel, { metrics: ['val/loss'] });
		expect(ws.panels[panel].title).toBe('val/loss');
		ws.setPanelConfig(panel, null);
		expect(ws.panels[panel].config).toEqual({ metrics: ['val/loss'] });

		ws.togglePinned(panel);
		ws.deletePanel(panel);
		expect(ws.findPanel(id)).toBe(-1);
		expect(ws.sections.map((s) => s.key)).not.toContain('Custom panels');
		expect(ws.layout.pinned).toEqual([]);
		// Built-in panels can't be deleted.
		ws.deletePanel(0);
		expect(ws.panels).toHaveLength(2);
	});

	it('keeps the custom section where the viewer moved it', () => {
		const ws = workspace([{ defs: [], logged: ['train/loss', 'val/loss'] }]);
		ws.restoreLayout();
		ws.addPanel({ metrics: ['val/loss'] });
		expect(ws.sections.map((s) => s.key)).toEqual(['Custom panels', 'train', 'val']);
		ws.moveSection('Custom panels', 2);
		expect(ws.sections.map((s) => s.key)).toEqual(['train', 'val', 'Custom panels']);
	});

	it('still shows an added panel whose metrics are gone, empty', () => {
		const ws = workspace([{ defs: [], logged: ['loss'] }]);
		ws.restoreLayout();
		const id = ws.addPanel({ metrics: ['renamed/loss'] });
		const view = ws.panels[ws.findPanel(id)];
		expect(view.metrics).toEqual([]);
		expect(view.title).toBe('renamed/loss');
	});
});

describe('the system section (D241)', () => {
	const page = (systemPending: boolean): RunPage => ({
		query: { page: 1, sort: 'created_at', order: 'desc', size: 100, search: '', filters: [] },
		total: 0,
		projectTotal: 0,
		active: 0,
		runs: [],
		metricCount: 2,
		num: [],
		text: [],
		series: [],
		axes: [],
		systemPending
	});
	const meta = (): ProjectMeta => ({
		entity: 'flock',
		project: 'system-section',
		pageSize: 100,
		now: 0,
		columns: [],
		groups: [],
		...metricSections(['train/loss'], ['system.cpu'])
	});

	it('starts folded while its curves are still to be read', () => {
		const m = meta();
		expect(
			new Workspace(
				() => m,
				() => page(true)
			).collapsed.has(SYSTEM_SECTION)
		).toBe(true);
		expect(
			new Workspace(
				() => m,
				() => page(false)
			).collapsed.has(SYSTEM_SECTION)
		).toBe(false);
	});

	it('stays last when moved', () => {
		const m = meta();
		const ws = new Workspace(
			() => m,
			() => page(true)
		);
		ws.moveSection(SYSTEM_SECTION, 0);
		expect(ws.sections.map((s) => s.key)).toEqual(['train', SYSTEM_SECTION]);
	});
});

describe('run actions', () => {
	it('offers Compare for two runs and Compare with… for one, under their own keys', () => {
		const ws = workspace([
			{ defs: [], logged: [] },
			{ defs: [], logged: [] }
		]);
		const one = runActions(ws, [0], true);
		const two = runActions(ws, [0, 1], true);
		// The palette pairs two runs only on 'compare': one run must never read as a pair.
		expect(one.map((a) => a.key)).toContain('compare-with');
		expect(one.map((a) => a.key)).not.toContain('compare');
		expect(two.map((a) => a.key)).toContain('compare');
		expect(one.find((a) => a.key === 'compare-with')?.href).toBe(
			'/evals/flock/compare?a=midterm-nanogpt/r0'
		);
	});
});
