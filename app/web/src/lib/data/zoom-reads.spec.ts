import { encode } from './snapshot.fixture.ts';
import { decodeWorkspace } from './snapshot.ts';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Series } from '#lib/chart/series.ts';
import type { XAxis } from '#lib/chart/axes.ts';
import type { ProjectMeta, RunPage, WorkspaceData } from '#lib/types.ts';
import {
	curvesRead,
	historyParams,
	historyRead,
	withZoomed,
	ZOOM_WAIT_MS,
	ZoomReads,
	zoomParams,
	zoomRequest,
	type ZoomCurves
} from './zoom-reads.ts';

const meta = {
	metrics: [
		{ key: 'loss', stream: 'history' },
		{ key: 'acc', stream: 'history' },
		{ key: 'cpu', stream: 'system' }
	]
} as unknown as ProjectMeta;

/** A curve of `raw` points from 0, sampled to 101: what a page holds of a long run. */
const sampled = (raw: number) =>
	new Series(new Float32Array(101), null, { x0: 0, dx: (raw - 1) / 100, raw: 101 });

/** Runs a and b, each with loss and acc over steps 0..10,000 and cpu over 1,000 s. */
const page = {
	runs: [{ id: 'a' }, { id: 'b' }],
	metricCount: 3,
	points: 120,
	systemPoints: 150,
	series: [0, 1].flatMap(() => [sampled(10_001), sampled(10_001), sampled(1001)])
} as unknown as RunPage;
for (const s of page.series) s!.rows = 10_001;

const STEP: XAxis = { id: '_step', kind: 'step', label: 'Step', map: null, relative: false };
const GLOBAL: XAxis = { ...STEP, id: 'global', label: 'global', map: 'global' };
const loss = { stream: 'history' as const, metrics: [0] };
const noMap = () => NaN;

const explicit = (x: number[], y: number[]) =>
	new Series(Float32Array.from(y), Float64Array.from(x));

describe('a zoom’s request (D264)', () => {
	it('reads the plotted runs within the range, at the page’s cap', () => {
		const req = zoomRequest(meta, page, loss, STEP, [0, 1000], [0, 1, 1], noMap)!;
		expect(req).toMatchObject({ runs: ['a', 'b'], keys: ['loss'], from: 0, to: 1000 });
		expect(zoomParams(req, req.keys).toString()).toBe(
			'runs=a%2Cb&points=120&keys=loss&x_min=0&x_max=1000'
		);
	});

	it('maps a step metric’s range back to steps, over every run drawn', () => {
		// Run a logs global = 16·step; run b global = 8·step.
		const stepAt = (row: number, _: XAxis, x: number) => x / (row === 0 ? 16 : 8);
		const req = zoomRequest(meta, page, loss, GLOBAL, [160, 330], [0, 1], stepAt)!;
		expect([req.from, req.to]).toEqual([10, 42]);
		expect(zoomRequest(meta, page, loss, GLOBAL, [160, 330], [0, 1], noMap)).toBeNull();
	});

	it('leaves an open end of a set range open', () => {
		const req = zoomRequest(meta, page, loss, STEP, [9000, Infinity], [0], noMap)!;
		expect(zoomParams(req, req.keys).has('x_max')).toBe(false);
		expect(zoomParams(req, req.keys).get('x_min')).toBe('9000');
	});

	it('reads nothing where it would add little detail (D267)', () => {
		// Most of the page's span: the page's points are nearly as dense.
		expect(zoomRequest(meta, page, loss, STEP, [1000, 9000], [0, 1], noMap)).toBeNull();
		expect(zoomRequest(meta, page, loss, STEP, [4000, Infinity], [0], noMap)).toBeNull();
		expect(zoomRequest(meta, page, loss, STEP, [2000, 6000], [0], noMap)).not.toBeNull();
		// Past every curve's end.
		expect(zoomRequest(meta, page, loss, STEP, [20_000, 30_000], [0], noMap)).toBeNull();
		// The page has every point already.
		const whole = { ...page, series: [new Series(new Float32Array(50), null)] } as RunPage;
		expect(zoomRequest(meta, whole, loss, STEP, [10, 20], [0], noMap)).toBeNull();
	});

	it('reads system metrics on their runtime, mapping wall time back to it', () => {
		const cpu = { stream: 'system' as const, metrics: [2] };
		const RUNTIME: XAxis = { ...STEP, id: '_runtime', kind: 'duration' };
		const req = zoomRequest(meta, page, cpu, RUNTIME, [10, 20], [0], noMap)!;
		expect(zoomParams(req, req.keys).toString()).toBe(
			'runs=a&system=true&history=false&system_points=150&keys=cpu&x_min=10&x_max=20'
		);
		const WALL: XAxis = { ...STEP, id: '_timestamp', kind: 'time', map: '_timestamp' };
		// The run started at 1.79e9: its runtime is the wall time less that.
		const runtime = (_: number, __: XAxis, x: number) => x - 1.79e9;
		const wall = zoomRequest(meta, page, cpu, WALL, [1.79e9 + 10.5, 1.79e9 + 20.5], [0], runtime)!;
		expect([wall.from, wall.to]).toEqual([10, 21]);
		expect(wall.axis).toBe('_timestamp');
	});

	it('reads nothing without runs or metrics', () => {
		expect(zoomRequest(meta, page, loss, STEP, [0, 1], [], noMap)).toBeNull();
		expect(zoomRequest(meta, page, { ...loss, metrics: [] }, STEP, [0, 1], [0], noMap)).toBeNull();
	});
});

describe('zoom reads (D264)', () => {
	let fetched: { params: URLSearchParams; signal: AbortSignal }[];
	let shown: Map<string, ZoomCurves | null>;
	let reads: ZoomReads;

	const answer: WorkspaceData = {
		meta: { metrics: [{ key: 'loss', stream: 'history' }] },
		page: { runs: [{ id: 'b' }], metricCount: 1, series: [explicit([10, 11], [1, 2])] }
	} as unknown as WorkspaceData;

	beforeEach(() => {
		vi.useFakeTimers();
		fetched = [];
		shown = new Map();
		reads = new ZoomReads(
			page,
			curvesRead(meta, page, async (params, signal) => {
				fetched.push({ params, signal });
				return answer;
			}),
			(panel, curves) => shown.set(panel, curves)
		);
	});
	afterEach(() => vi.useRealTimers());

	const req = (range: [number, number], metrics = [0]) =>
		zoomRequest(meta, page, { stream: 'history', metrics }, STEP, range, [0, 1], noMap);

	it('waits for the zoom to hold, then puts the curves in their page slots', async () => {
		reads.show('p1', req([0, 100]));
		await vi.advanceTimersByTimeAsync(ZOOM_WAIT_MS - 1);
		expect(fetched).toHaveLength(0);
		await vi.advanceTimersByTimeAsync(1);
		expect(fetched).toHaveLength(1);
		const curves = shown.get('p1')!;
		expect(curves.page).toBe(page);
		expect(curves.axis).toBe('_step');
		expect([...curves.series.keys()]).toEqual([3]); // run b (row 1), loss (metric 0)
		reads.show('p1', req([0, 100])); // the same again: nothing more to read
		await vi.advanceTimersByTimeAsync(ZOOM_WAIT_MS);
		expect(fetched).toHaveLength(1);
	});

	it('reads panels zoomed alike once, with every one’s metrics', async () => {
		reads.show('p1', req([0, 100]));
		reads.show('p2', req([0, 100], [1]));
		await vi.advanceTimersByTimeAsync(ZOOM_WAIT_MS);
		expect(fetched).toHaveLength(1);
		expect(fetched[0].params.getAll('keys')).toEqual(['loss', 'acc']);
		expect(shown.get('p2')?.series).toBe(shown.get('p1')?.series);
	});

	it('drops a range zoomed past before it was read, and aborts one being read', async () => {
		reads.show('p1', req([0, 100]));
		reads.show('p1', req([0, 50]));
		await vi.advanceTimersByTimeAsync(ZOOM_WAIT_MS);
		expect(fetched.map((f) => f.params.get('x_max'))).toEqual(['50']);

		let release = () => {};
		reads = new ZoomReads(
			page,
			curvesRead(meta, page, (params, signal) => {
				fetched.push({ params, signal });
				return new Promise((resolve) => (release = () => resolve(answer)));
			}),
			(panel, curves) => shown.set(panel, curves)
		);
		shown.clear();
		reads.show('p1', req([0, 100]));
		await vi.advanceTimersByTimeAsync(ZOOM_WAIT_MS);
		const first = fetched.at(-1)!;
		reads.show('p1', req([20, 30]));
		expect(first.signal.aborted).toBe(true);
		release();
		await vi.advanceTimersByTimeAsync(0);
		expect(shown.has('p1')).toBe(false); // the aborted read's answer isn't shown
	});

	it('goes back to the page’s curves when unzoomed', async () => {
		reads.show('p1', req([0, 100]));
		await vi.advanceTimersByTimeAsync(ZOOM_WAIT_MS);
		expect(shown.get('p1')).toBeTruthy();
		reads.show('p1', null);
		expect(shown.get('p1')).toBeNull();
	});

	it('aborts everything when the page goes', async () => {
		reads.show('p1', req([0, 100]));
		reads.stop();
		await vi.advanceTimersByTimeAsync(ZOOM_WAIT_MS);
		expect(fetched).toHaveLength(0);
	});
});

describe('zoom reads on a run’s page and evals compare (D268)', () => {
	/** A run's page of 23,593 lines, read at 2000 points: sampled, so its curves carry envelopes. */
	const runPage = (rows: { id: string; project: string }[]) => {
		const y = new Float32Array(2000);
		const x = Float64Array.from({ length: 2000 }, (_, i) => Math.round((i * 23_592) / 1999));
		return {
			runs: rows.map(({ id }) => ({ id })),
			metricCount: 3,
			points: 2000,
			systemPoints: 2000,
			historyOf: rows.map(({ project }) => ({ entity: 'org', project })),
			series: rows.flatMap(() => [
				new Series(y, x, undefined, { lo: y, hi: y }),
				new Series(y, x, undefined, { lo: y, hi: y }),
				null
			])
		} as unknown as RunPage;
	};

	it('reads a zoom of a sampled curve, and not one sent whole (D267)', () => {
		const one = runPage([{ id: 'r', project: 'p' }]);
		const req = zoomRequest(meta, one, loss, STEP, [1190, 1310], [0], noMap)!;
		expect(req).toMatchObject({ runs: ['r'], keys: ['loss'], from: 1190, to: 1310, points: 2000 });
		expect(historyParams(req, req.keys).toString()).toBe(
			'stream=history&keys=loss&max_points=2000&x_min=1190&x_max=1310'
		);
		expect(zoomRequest(meta, one, loss, STEP, [0, 20_000], [0], noMap)).toBeNull();
		const whole = {
			...one,
			series: [new Series(new Float32Array(50), null), null, null]
		} as RunPage;
		expect(zoomRequest(meta, whole, loss, STEP, [10, 20], [0], noMap)).toBeNull();
	});

	it('reads each run’s history in its own project, into the run’s slots', async () => {
		vi.useFakeTimers();
		try {
			const pair = runPage([
				{ id: 'a', project: 'p' },
				{ id: 'b', project: 'q' }
			]);
			const paths: string[] = [];
			const buffer = encode({
				runs: [{ id: 'a', name: 'a', ordinal: 0, lines: 5000, system_lines: 0, state: 'running' }],
				columns: [],
				numeric: {},
				text: {},
				metrics: ['loss', 'acc'],
				series: [
					{ x: [1189, 1190, 1191], y: [1, 2, NaN], env: { lo: [0, 2, NaN], hi: [1, 3, NaN] } },
					null
				]
			});
			const answer = decodeWorkspace(buffer, { ...pair.query, size: 1 });
			const shown = new Map<string, ZoomCurves | null>();
			const reads = new ZoomReads(
				pair,
				historyRead(meta, pair, async (path) => {
					paths.push(path);
					return answer;
				}),
				(panel, curves) => shown.set(panel, curves)
			);
			const both = { stream: 'history' as const, metrics: [0, 1] };
			reads.show('p1', zoomRequest(meta, pair, both, STEP, [1190, 1310], [0, 1], noMap));
			await vi.advanceTimersByTimeAsync(ZOOM_WAIT_MS);
			const q = 'stream=history&keys=loss&keys=acc&max_points=2000&x_min=1190&x_max=1310';
			expect(paths).toEqual([
				`/api/projects/org/p/runs/a/curves?${q}`,
				`/api/projects/org/q/runs/b/curves?${q}`
			]);
			const curves = shown.get('p1')!;
			expect([...curves.series.keys()]).toEqual([0, 3]); // loss of a and of b; acc had none
			const s = curves.series.get(3)!;
			expect([...s.x]).toEqual([1189, 1190, 1191]);
			expect([...s.envelope!.hi]).toEqual([1, 3, NaN]);
			reads.show('p1', null);
			expect(shown.get('p1')).toBeNull(); // unzoomed: the page's curves again
		} finally {
			vi.useRealTimers();
		}
	});
});

describe('a zoomed panel’s line (D264)', () => {
	it('puts the points read for the range in place of the page’s there', () => {
		const base = new Series(
			Float32Array.from({ length: 11 }, () => 1),
			null,
			{ x0: 0, dx: 1, raw: 101 },
			{
				lo: Float32Array.from({ length: 11 }, () => 1),
				hi: Float32Array.from({ length: 11 }, (_, i) => (i === 5 ? 9 : 1))
			}
		); // every 10th step of 0..100, with a spike's envelope at 50
		const part = explicit([39, 45, 50, 55, 61], [2, 2, 9, 2, 2]);
		const s = withZoomed(base, part);
		expect(Array.from(s.x)).toEqual([0, 10, 20, 30, 39, 45, 50, 55, 61, 70, 80, 90, 100]);
		expect(Array.from(s.y)).toEqual([1, 1, 1, 1, 2, 2, 9, 2, 2, 1, 1, 1, 1]);
		expect(s.envelope!.hi[0]).toBe(1);
		expect(s.envelope!.hi[6]).toBe(9);
		expect(withZoomed(base, part)).toBe(s); // memoised
	});

	it('keeps points logged live after the range was read', () => {
		const base = explicit([0, 50, 100], [1, 1, 1]);
		const part = explicit([90, 95, 100], [2, 2, 2]);
		const before = withZoomed(base, part);
		base.append([101, 102], [3, 3]);
		const after = withZoomed(base, part);
		expect(after).not.toBe(before);
		expect(Array.from(after.x)).toEqual([0, 50, 90, 95, 100, 101, 102]);
	});

	it('draws a slot the page had no curve in', () => {
		const part = explicit([5, 6], [1, 2]);
		expect(Array.from(withZoomed(null, part).y)).toEqual([1, 2]);
	});
});
