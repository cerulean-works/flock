import { encode } from './snapshot.fixture.ts';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Series, slotOf } from '#lib/chart/series.ts';
import type { RunDetail, WorkspaceData } from '#lib/types.ts';
import { SYSTEM_SECTION, Workspace } from '#lib/workspace/workspace.svelte.ts';
import { curvesState, releasePageReads, showCurves } from './page-reads.ts';
import { PAIR_POINTS, RUN_POINTS, pairWorkspace, runWorkspace, decodeRunCurves } from './run.ts';

const run = (id: string) =>
	({
		id,
		entity: 'acme',
		project: 'bert',
		display_name: id,
		state: 'running',
		tags: [],
		group: null,
		job_type: null,
		notes: null,
		metric_defs: [],
		system_keys: [],
		history_line_count: 5000,
		system_line_count: 0
	}) as unknown as RunDetail;

/** 5,000 lines read at 3 points, as `max_points=3` sends them: a spike to 9 and a dip to -4. */
const row = { id: 'r', name: 'r', ordinal: 0, lines: 5000, system_lines: 40, state: 'running' };
const base = { runs: [row], columns: [], numeric: {}, text: {} };
const sampled = encode({
	...base,
	metrics: ['acc', 'loss'],
	series: [
		{ x: [0, 1], y: [0.5, 0.6] },
		{ x: [0, 2500, 4999], y: [1, 1, NaN], env: { lo: [1, -4, NaN], hi: [9, 1, NaN] } }
	]
});

describe('history curves as chart lines (D248)', () => {
	it('carries a sampled curve envelope', () => {
		const s = decodeRunCurves(sampled).series.get('loss')!;
		expect(Array.from(s.y)).toEqual([1, 1, NaN]);
		expect(Array.from(s.envelope!.lo)).toEqual([1, -4, NaN]);
		expect(Array.from(s.envelope!.hi)).toEqual([9, 1, NaN]);
		// The chart fits the spike and the dip.
		expect([s.min, s.max]).toEqual([-4, 9]);
	});

	it('leaves a curve sent whole without one', () => {
		const s = decodeRunCurves(sampled).series.get('acc')!;
		expect(s.envelope).toBeNull();
		expect([s.min, s.max]).toEqual([0.5, 0.6000000238418579]);
	});

	it('keeps it on the run page, and appends live points after it', () => {
		const { page } = runWorkspace(run('r'), sampled, 0);
		// Metrics in plot order: acc, then loss.
		const [acc, loss] = page.series;
		expect(acc!.envelope).toBeNull();
		expect(Array.from(loss!.envelope!.hi)).toEqual([9, 1, NaN]);
		expect(loss!.append([5000, 5001], [2, 30])).toBe(true);
		expect(Array.from(loss!.envelope!.lo)).toEqual([1, -4, NaN, 2, 30]);
		expect(Array.from(loss!.envelope!.hi)).toEqual([9, 1, NaN, 2, 30]);
		expect(loss!.max).toBe(30);
	});

	it('keeps it on the evals compare page, for both runs', () => {
		const { data } = pairWorkspace(
			{ run: run('a'), history: sampled },
			{ run: run('b'), history: sampled },
			0
		);
		const envelopes = data.page.series.map((s) => s?.envelope?.lo[1] ?? null);
		expect(envelopes).toEqual([null, -4, null, -4]);
	});
});

describe('visible history of an active run', () => {
	afterEach(() => vi.unstubAllGlobals());

	it('loads a named curve even if live points arrived first, and keeps them after the snapshot', async () => {
		const detail = {
			...run('r'),
			history_keys: ['loss', '_step', 'acc'],
			metric_defs: [{ key: 'loss', step: 'acc' }]
		};
		const { meta, page } = runWorkspace(detail, null, 0);
		const ws = new Workspace(
			() => meta,
			() => page
		);
		expect(meta.metrics.map((m) => m.key)).toEqual(['acc', 'loss']);
		expect(page.axes[0].history.has('acc')).toBe(true);
		expect(page.runs[0].lines).toBe(5000);
		const loss = ws.metricOf('history', 'loss')!;
		page.series[loss] = new Series(Float32Array.of(10), Float64Array.of(5001));
		const request = vi.fn(async () => new Response(sampled));
		vi.stubGlobal('fetch', request);
		vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
			cb(0);
			return 1;
		});
		expect(curvesState(ws, [loss])).toBe('loading');
		showCurves(ws, [loss]);
		await vi.waitFor(() => expect(curvesState(ws, [loss])).toBe('ready'));
		expect(request).toHaveBeenCalledTimes(1);
		expect(request).toHaveBeenCalledWith(
			'/api/projects/acme/bert/runs/r/curves?stream=history&mappings=true&keys=loss&max_points=2000',
			expect.anything()
		);
		expect([...page.series[loss]!.x]).toEqual([0, 2500, 4999, 5001]);
		expect(page.series[loss]!.y.at(-1)).toBe(10);
		showCurves(ws, [loss]);
		expect(request).toHaveBeenCalledTimes(1);
	});
});

describe('system curves, read once the System section is shown (D269)', () => {
	/** A GPU run: two system metrics, named by the run, and the times wandb keeps. */
	const gpu = (id: string, project = 'bert') =>
		({
			...run(id),
			project,
			system_keys: ['_runtime', '_timestamp', 'system.gpu.0.gpu', 'system.cpu'],
			system_line_count: 40
		}) as RunDetail;
	/** A system read of `keys`, at the page's cap, sampled with an envelope. */
	const systemRead = (keys: string[], mappings: boolean) =>
		encode({
			...base,
			metrics: [],
			systemMetrics: keys,
			series: keys.map(() => ({
				x: [0, 10, 20],
				y: [1, 2, 3],
				env: { lo: [0, 2, 3], hi: [5, 2, 3] }
			})),
			axes: {
				keys: [],
				system: mappings ? ['_timestamp'] : [],
				curves: mappings
					? [
							[
								[0, 10, 20],
								[1000, 1010, 1021]
							]
						]
					: []
			}
		});

	let fetches: string[];
	beforeEach(() => {
		fetches = [];
		vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
			cb(0);
			return 1;
		});
		vi.stubGlobal(
			'fetch',
			vi.fn(async (input: RequestInfo | URL) => {
				const url = new URL(String(input), 'http://flock.test');
				fetches.push(String(input));
				const keys = url.searchParams.getAll('keys');
				return new Response(systemRead(keys, url.searchParams.get('mappings') === 'true'));
			})
		);
	});
	afterEach(() => vi.unstubAllGlobals());

	const workspaceOf = (data: WorkspaceData) =>
		new Workspace(
			() => data.meta,
			() => data.page
		);
	const systemMetrics = (data: WorkspaceData) =>
		data.meta.metrics.flatMap((m, i) => (m.stream === 'system' ? [i] : []));
	const settled = () => new Promise((resolve) => setTimeout(resolve, 0));

	it('names them on a run page, without curves, and folds the System section', () => {
		const data = runWorkspace(gpu('r'), sampled, 0);
		const system = systemMetrics(data);
		expect(system.map((m) => data.meta.metrics[m].key)).toEqual(['system.cpu', 'system.gpu.0.gpu']);
		expect(system.map((m) => data.page.series[m])).toEqual([null, null]);
		expect(data.page.systemPending).toBe(true);
		expect(data.page.systemPoints).toBe(RUN_POINTS);
		expect(data.meta.sections.some((s) => s.key === SYSTEM_SECTION)).toBe(true);
		expect(workspaceOf(data).collapsed.has(SYSTEM_SECTION)).toBe(true);
		// A run with no system metrics has nothing to fold.
		const plain = runWorkspace(run('p'), sampled, 0);
		expect(plain.page.systemPending).toBe(false);
	});

	it('reads the shown panels’ curves from the run’s history, at the page’s cap', async () => {
		const data = runWorkspace(gpu('r'), sampled, 0);
		const ws = workspaceOf(data);
		const [cpu, gpuMetric] = systemMetrics(data);
		// Logged metrics are on the page already: showing them reads nothing.
		showCurves(ws, [0, 1]);
		expect(fetches).toEqual([]);
		showCurves(ws, [cpu]);
		await settled();
		expect(fetches).toEqual([
			'/api/projects/acme/bert/runs/r/curves?stream=system&mappings=true&keys=system.cpu&max_points=2000'
		]);
		const s = data.page.series[cpu]!;
		expect(Array.from(s.x)).toEqual([0, 10, 20]);
		expect(Array.from(s.envelope!.hi)).toEqual([5, 2, 3]);
		expect(Array.from(data.page.axes[0].system.get('_timestamp')!.x)).toEqual([0, 10, 20]);
		expect(ws.metricVersion.get('system.cpu')).toBe(1);
		// Read once; the next panel reads only its own, without the times again.
		showCurves(ws, [cpu, gpuMetric]);
		await settled();
		expect(fetches.slice(1)).toEqual([
			'/api/projects/acme/bert/runs/r/curves?stream=system&mappings=false&keys=system.gpu.0.gpu&max_points=2000'
		]);
		releasePageReads(data.page);
	});

	it('keeps live points that came before the read after it', async () => {
		const data = runWorkspace(gpu('r'), sampled, 0);
		const ws = workspaceOf(data);
		const [cpu] = systemMetrics(data);
		// Live points streamed from the run's line count, before the read landed: some the read
		// has too (x 20), some it hasn't (30, 40).
		data.page.series[cpu] = new Series(
			new Float32Array([3, 4, 5]),
			Float64Array.from([20, 30, 40])
		);
		data.page.axes[0].system.get('_timestamp')!.append([20, 30, 40], [1021, 1031, 1045]);
		showCurves(ws, [cpu]);
		await settled();
		const s = data.page.series[cpu]!;
		expect(Array.from(s.x)).toEqual([0, 10, 20, 30, 40]);
		expect(Array.from(s.y)).toEqual([1, 2, 3, 4, 5]);
		expect(Array.from(data.page.axes[0].system.get('_timestamp')!.y)).toEqual([
			1000, 1010, 1021, 1031, 1045
		]);
		// Live points after the read extend the same line.
		expect(s.append([50], [6])).toBe(true);
		expect(s.n).toBe(6);
		releasePageReads(data.page);
	});

	it('shows a panel as loading until its curves are read, and says when a read failed', async () => {
		const data = runWorkspace(gpu('r'), sampled, 0);
		const ws = workspaceOf(data);
		const [cpu, gpuMetric] = systemMetrics(data);
		// Logged metrics came with the page.
		expect(curvesState(ws, [0])).toBe('ready');
		expect(curvesState(ws, [cpu])).toBe('loading');
		showCurves(ws, [cpu]);
		expect(curvesState(ws, [cpu])).toBe('loading');
		await settled();
		expect(curvesState(ws, [cpu])).toBe('ready');
		expect(ws.curvesSettled).toBe(1);
		// A failed read isn't loading forever; showing the panel again reads it again.
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => new Response('nope', { status: 502 }))
		);
		vi.spyOn(console, 'error').mockImplementation(() => {});
		showCurves(ws, [gpuMetric]);
		await settled();
		expect(curvesState(ws, [gpuMetric])).toBe('failed');
		expect(curvesState(ws, [cpu, gpuMetric])).toBe('failed');
		showCurves(ws, [gpuMetric]);
		expect(curvesState(ws, [gpuMetric])).toBe('loading');
		releasePageReads(data.page);
	});

	it('reads nothing into a page left behind', async () => {
		const data = runWorkspace(gpu('r'), sampled, 0);
		const ws = workspaceOf(data);
		const [cpu] = systemMetrics(data);
		vi.stubGlobal('requestAnimationFrame', () => 1);
		showCurves(ws, [cpu]);
		releasePageReads(data.page);
		await settled();
		expect(fetches).toEqual([]);
		expect(data.page.series[cpu]).toBeNull();
	});

	it('reads each side of evals compare from its own project', async () => {
		const { data } = pairWorkspace(
			{ run: gpu('a'), history: sampled },
			{ run: gpu('b', 'gpt'), history: sampled },
			0
		);
		expect(data.page.systemPending).toBe(true);
		expect(data.page.systemPoints).toBe(PAIR_POINTS);
		const ws = workspaceOf(data);
		expect(ws.collapsed.has(SYSTEM_SECTION)).toBe(true);
		const [cpu] = systemMetrics(data);
		showCurves(ws, [cpu]);
		await settled();
		expect(fetches.map((u) => u.split('?')[0])).toEqual([
			'/api/projects/acme/bert/runs/a/curves',
			'/api/projects/acme/gpt/runs/b/curves'
		]);
		for (const row of [0, 1])
			expect(data.page.series[slotOf(data.page.metricCount, row, cpu)]!.n).toBe(3);
		releasePageReads(data.page);
	});
});
