import { describe, expect, it } from 'vitest';
import { Series } from '#lib/chart/series.ts';
import { base64ToBytes } from '#lib/utils.ts';
import { loadColumns, releasePageReads, rememberCell } from './page-reads.ts';
import { mergeCurves } from './pending.ts';
import { decodeWorkspace, metricSections } from './snapshot.ts';

const QUERY = {
	page: 1,
	sort: 'created_at',
	order: 'desc' as const,
	size: 100,
	search: '',
	filters: []
};

interface TestSeries {
	y: number[];
	/** Explicit steps; omitted for regular series. */
	x?: number[];
	/** A system metric's runtimes as f32 offsets from `base` (D242), in place of `x`. */
	sysX?: { base: number; offsets: number[] };
	/** A logged metric's whole steps as u32 offsets from `base` (D243), in place of `x`. */
	stepX?: { base: number; offsets: number[] };
	regular?: { raw: number; x0: number; dx: number };
	/** A sampled series' envelope (D248): per point, its rows' least and greatest value. */
	env?: { lo: number[]; hi: number[] };
}

/** Builds an FLK2 snapshot exactly as app/api/src/api/dashboard.py lays it out. */
function encode(opts: {
	runs: {
		id: string;
		name: string;
		state: string;
		ordinal: number;
		lines: number;
		system_lines: number;
		metric_defs?: unknown[];
	}[];
	columns: { key: string; kind: string }[];
	metrics: string[];
	systemMetrics?: string[];
	numeric: Record<number, number[]>;
	text: Record<number, unknown[]>;
	series: (TestSeries | null)[];
	/** x-axis mappings, from servers that send them: per run and axis, knots (x, y) or null. */
	axes?: { keys: string[]; system: string[]; curves: ([number[], number[]] | null)[] };
	/** More header fields (`pending`, `metric_runs`...). */
	extra?: Record<string, unknown>;
}): ArrayBuffer {
	const numericCols = Object.keys(opts.numeric).map(Number);
	// Servers from before envelopes (D248) send none.
	const withEnv = opts.series.some((s) => s?.env);
	const envMeta = opts.series.map(() => -1);
	const envLo: number[] = [];
	const envHi: number[] = [];
	opts.series.forEach((s, i) => {
		if (!s?.env) return;
		envMeta[i] = envLo.length;
		envLo.push(...s.env.lo);
		envHi.push(...s.env.hi);
	});
	const meta: number[] = [];
	const xs: number[] = [];
	const ys: number[] = [];
	const sysXs: number[] = [];
	const stepXs: number[] = [];
	for (const s of opts.series) {
		if (!s) {
			meta.push(0, 0, 0, 0, 0, -1);
			continue;
		}
		const r = s.regular;
		if (s.stepX) {
			meta.push(ys.length, s.y.length, s.y.length, s.stepX.base, 1, stepXs.length);
			stepXs.push(...s.stepX.offsets);
			ys.push(...s.y);
			continue;
		}
		if (s.sysX) {
			meta.push(ys.length, s.y.length, s.y.length, s.sysX.base, 0, sysXs.length);
			sysXs.push(...s.sysX.offsets);
			ys.push(...s.y);
			continue;
		}
		meta.push(
			ys.length,
			s.y.length,
			r?.raw ?? s.y.length,
			r?.x0 ?? 0,
			r?.dx ?? 0,
			r ? -1 : xs.length
		);
		if (!r) xs.push(...s.x!);
		ys.push(...s.y);
	}
	const axisMeta: number[] = [];
	const axisValues: number[] = [];
	for (const c of opts.axes?.curves ?? []) {
		axisMeta.push(axisValues.length, c ? c[0].length : 0);
		if (c) axisValues.push(...c[0], ...c[1]);
	}
	const header = new TextEncoder().encode(
		JSON.stringify({
			...(opts.axes && {
				axes: opts.axes.keys,
				system_axes: opts.axes.system,
				axes_len: axisValues.length
			}),
			entity: 'flock',
			project: 'p',
			now: 1_800_000_000,
			total: 7,
			active: 1,
			offset: 0,
			runs: opts.runs,
			columns: opts.columns,
			metrics: opts.metrics,
			system_metrics: opts.systemMetrics ?? [],
			numeric: numericCols,
			text: opts.text,
			points: 500,
			x_len: xs.length,
			y_len: ys.length,
			// Servers from before f32 system runtimes (D242) send none.
			...(opts.series.some((x) => x?.sysX) && { sys_x_len: sysXs.length }),
			...(opts.series.some((x) => x?.stepX) && { step_x_len: stepXs.length }),
			...(withEnv && { env_len: envLo.length }),
			...opts.extra
		})
	);
	const start = (8 + header.length + 7) & ~7;
	const R = opts.runs.length;
	const yEnd =
		start +
		(numericCols.length * R + meta.length + xs.length) * 8 +
		(stepXs.length + ys.length + sysXs.length) * 4;
	const axesAt = (yEnd + 7) & ~7;
	const axesEnd = axesAt + (axisMeta.length + axisValues.length) * 8;
	const envAt = axesEnd;
	const size = withEnv ? envAt + envMeta.length * 8 + envLo.length * 8 : opts.axes ? axesEnd : yEnd;
	const buf = new ArrayBuffer(size);
	const view = new DataView(buf);
	view.setUint32(0, 0x324b4c46, true);
	view.setUint32(4, header.length, true);
	new Uint8Array(buf, 8).set(header);
	let pos = start;
	for (const c of numericCols) {
		new Float64Array(buf, pos, R).set(opts.numeric[c]);
		pos += R * 8;
	}
	new Float64Array(buf, pos, meta.length).set(meta);
	pos += meta.length * 8;
	new Float64Array(buf, pos, xs.length).set(xs);
	pos += xs.length * 8;
	new Uint32Array(buf, pos, stepXs.length).set(stepXs);
	pos += stepXs.length * 4;
	new Float32Array(buf, pos, ys.length).set(ys);
	new Float32Array(buf, pos + ys.length * 4, sysXs.length).set(sysXs);
	if (opts.axes) {
		new Float64Array(buf, axesAt, axisMeta.length).set(axisMeta);
		new Float64Array(buf, axesAt + axisMeta.length * 8, axisValues.length).set(axisValues);
	}
	if (withEnv) {
		new Float64Array(buf, envAt, envMeta.length).set(envMeta);
		const lo = envAt + envMeta.length * 8;
		new Float32Array(buf, lo, envLo.length).set(envLo);
		new Float32Array(buf, lo + envLo.length * 4, envHi.length).set(envHi);
	}
	return buf;
}

const sample = () =>
	encode({
		runs: [
			{ id: 'a', name: 'run-a', state: 'running', ordinal: 3, lines: 40, system_lines: 6 },
			{ id: 'b', name: 'run-b', state: 'finished', ordinal: 1, lines: 10, system_lines: 0 }
		],
		columns: [
			{ key: 'state', kind: 'state' },
			{ key: 'created_at', kind: 'time' },
			{ key: 'config.lr', kind: 'num' },
			{ key: 'summary.loss', kind: 'num' }
		],
		metrics: ['loss', 'train/acc'],
		systemMetrics: ['system.cpu'],
		numeric: { 1: [1_799_999_000, 1_799_990_000], 2: [0.1, NaN], 3: [0.5, 0.25] },
		text: { 0: ['running', 'finished'] },
		// per run: loss, train/acc, system.cpu (against runtime seconds)
		series: [
			{ y: [3, 2, 1], regular: { raw: 5, x0: 0, dx: 10 } },
			{ y: [0.5, 0.75], x: [3, 17] },
			{ y: [12, 80], x: [2.5, 17.5] },
			null,
			{ y: [9], x: [0] },
			null
		]
	});

describe('workspace snapshot decoding', () => {
	it('decodes runs, column definitions and cells', () => {
		const { meta, page } = decodeWorkspace(sample(), QUERY);
		expect(page.runs.map((r) => [r.id, r.state, r.lines, r.systemLines])).toEqual([
			['a', 'running', 40, 6],
			['b', 'finished', 10, 0]
		]);
		expect(page.total).toBe(7);
		expect(page.active).toBe(1);
		expect(meta.now).toBe(1_800_000_000);
		expect(meta.columns.map((c) => [c.key, c.group, c.label, c.kind])).toEqual([
			['state', 'info', 'state', 'state'],
			['created_at', 'info', 'created', 'time'],
			['config.lr', 'config', 'lr', 'num'],
			['summary.loss', 'summary', 'loss', 'num']
		]);
		expect(Array.from(page.num[2]!)).toEqual([0.1, NaN]);
		expect(page.num[0]).toBeNull();
		expect(page.text[0]).toEqual(['running', 'finished']);
	});

	it('reconstructs regular steps and keeps explicit ones', () => {
		const { page } = decodeWorkspace(sample(), QUERY);
		const regular = page.series[0]!;
		// raw indices for 3 of 5 samples: 0, 2, 4 → steps 0, 20, 40
		expect(Array.from(regular.x)).toEqual([0, 20, 40]);
		expect(Array.from(regular.y)).toEqual([3, 2, 1]);
		expect(Array.from(page.series[1]!.x)).toEqual([3, 17]);
		expect(page.series[3]).toBeNull();
		expect(page.series[4]!.n).toBe(1);
	});

	it('appends system metrics after logged ones, in their own section', () => {
		const { meta, page } = decodeWorkspace(sample(), QUERY);
		expect(page.metricCount).toBe(3);
		expect(meta.metrics.map((m) => [m.key, m.stream])).toEqual([
			['loss', 'history'],
			['train/acc', 'history'],
			['system.cpu', 'system']
		]);
		expect(meta.panels.map((p) => [p.id, p.metrics])).toEqual([
			['loss', [0]],
			['train/acc', [1]],
			['system:cpu', [2]]
		]);
		expect(meta.sections.at(-1)).toEqual({ key: 'system', panels: [2] });
		expect(Array.from(page.series[2]!.x)).toEqual([2.5, 17.5]);
		expect(Array.from(page.series[2]!.y)).toEqual([12, 80]);
		expect(page.series[5]).toBeNull();
	});

	it('survives the base64 path used for SSR inlining', () => {
		const bytes = new Uint8Array(sample());
		const b64 = btoa(String.fromCharCode(...bytes));
		const { page } = decodeWorkspace(base64ToBytes(b64).buffer, QUERY);
		expect(Array.from(page.series[0]!.y)).toEqual([3, 2, 1]);
	});

	it('reads x-axis mappings, after the padding that ends the y values', () => {
		const buf = encode({
			runs: [
				{ id: 'a', name: 'a', state: 'running', ordinal: 0, lines: 3, system_lines: 2 },
				{ id: 'b', name: 'b', state: 'finished', ordinal: 1, lines: 3, system_lines: 0 }
			],
			columns: [],
			metrics: ['loss'],
			numeric: {},
			text: {},
			// An odd number of y values: the mappings start after padding.
			series: [{ y: [3, 2, 1], x: [0, 1, 2] }, null],
			axes: {
				keys: ['_runtime', '_timestamp', 'train/step'],
				system: ['_timestamp'],
				curves: [
					[
						[0, 2],
						[0.5, 1.5]
					],
					[
						[0, 2],
						[1.79e9 + 0.25, 1.79e9 + 2]
					],
					[
						[0, 2],
						[16, 48]
					],
					[
						[0.5, 3.5],
						[1.79e9 + 1, 1.79e9 + 4]
					],
					[
						[0, 1],
						[7, 8]
					],
					null,
					null,
					null
				]
			}
		});
		const { page } = decodeWorkspace(buf, QUERY);
		const a = page.axes[0];
		expect([...a.history.keys()]).toEqual(['_runtime', '_timestamp', 'train/step']);
		expect(Array.from(a.history.get('_timestamp')!.y)).toEqual([1.79e9 + 0.25, 1.79e9 + 2]);
		expect(Array.from(a.history.get('train/step')!.x)).toEqual([0, 2]);
		expect(Array.from(a.system.get('_timestamp')!.x)).toEqual([0.5, 3.5]);
		expect(page.axes[1].history.get('train/step')!.n).toBe(0);
		expect(page.runs[0].defs).toEqual([]);
	});

	it('carries metric definitions, and leaves hidden metrics without a panel', () => {
		const buf = encode({
			runs: [
				{
					id: 'a',
					name: 'a',
					state: 'running',
					ordinal: 0,
					lines: 1,
					system_lines: 0,
					metric_defs: [
						{ glob: '*', step: 'gs' },
						{ key: 'debug', hidden: true }
					]
				}
			],
			columns: [],
			metrics: ['debug', 'gs', 'loss'],
			numeric: {},
			text: {},
			series: [
				{ y: [1], x: [0] },
				{ y: [1], x: [0] },
				{ y: [1], x: [0] }
			]
		});
		const { meta, page } = decodeWorkspace(buf, QUERY);
		expect(page.runs[0].defs[0]).toEqual({ glob: '*', step: 'gs' });
		expect(meta.metrics.map((m) => m.key)).toEqual(['debug', 'gs', 'loss']);
		expect(meta.panels.map((p) => p.id)).toEqual(['gs', 'loss']);
		// Servers from before mappings send none: every run still gets (empty) axes.
		expect(page.axes[0].history.size).toBe(0);
	});

	it('leaves a metric without a panel when no run on the page has points of it', () => {
		const run = (id: string, ordinal: number) => ({
			id,
			name: id,
			state: 'finished',
			ordinal,
			lines: 2,
			system_lines: 0
		});
		// `val/loss` is listed (the runs logged it), but every curve of it came back empty.
		const buf = encode({
			runs: [run('a', 0), run('b', 1)],
			columns: [],
			metrics: ['val/loss', 'val/loss_ema'],
			numeric: {},
			text: {},
			series: [null, { y: [1, 2], x: [0, 1] }, null, { y: [3], x: [1] }]
		});
		const { meta } = decodeWorkspace(buf, QUERY);
		expect(meta.metrics.map((m) => m.key)).toEqual(['val/loss', 'val/loss_ema']);
		expect(meta.panels.map((p) => p.id)).toEqual(['val/loss_ema']);
		expect(meta.sections).toEqual([{ key: 'val', panels: [0] }]);
	});

	it('rejects foreign payloads', () => {
		expect(() => decodeWorkspace(new ArrayBuffer(16), QUERY)).toThrow();
	});
});

describe('metric sections', () => {
	it('groups by prefix, unprefixed metrics first', () => {
		const { metrics, panels, sections } = metricSections([
			'eval/acc',
			'loss',
			'train/a',
			'train/b'
		]);
		expect(sections).toEqual([
			{ key: 'charts', panels: [1] },
			{ key: 'eval', panels: [0] },
			{ key: 'train', panels: [2, 3] }
		]);
		expect(metrics[1].section).toBe('charts');
		// A logged metric is a panel of its own, named and identified by its key.
		expect(panels[2]).toEqual({
			id: 'train/a',
			title: 'train/a',
			section: 'train',
			stream: 'history',
			format: 'num',
			metrics: [2]
		});
		expect(metrics[2].label).toBe('train/a');
	});

	it('orders a section by how many runs logged each metric, then by nesting', () => {
		const keys = [
			'train/a/deep',
			'train/b',
			'train/c/deep',
			'train/d',
			'train/e' // logged by fewer runs
		];
		const runs = [3, 3, 3, 3, 1];
		const { panels, sections } = metricSections(keys, [], new Set(), (m) => runs[m]);
		const train = sections.find((s) => s.key === 'train')!;
		expect(train.panels.map((p) => panels[p].id)).toEqual([
			'train/b',
			'train/d',
			'train/a/deep',
			'train/c/deep',
			'train/e'
		]);
	});

	it('puts loss, gradient norm and learning rate first', () => {
		const keys = [
			'train/accuracy',
			'train/learning_rate',
			'train/grad_norm',
			'train/loss_ema',
			'train/lrfoo',
			'train/loss',
			'train/lr',
			'loss'
		];
		const runs = [5, 1, 1, 1, 5, 1, 1, 1];
		const { panels, sections } = metricSections(keys, [], new Set(), (m) => runs[m]);
		const ids = (key: string) =>
			sections.find((s) => s.key === key)!.panels.map((p) => panels[p].id);
		expect(ids('train')).toEqual([
			'train/loss_ema',
			'train/loss',
			'train/grad_norm',
			'train/learning_rate',
			'train/lr',
			'train/accuracy',
			'train/lrfoo'
		]);
		expect(ids('charts')).toEqual(['loss']);
	});

	it('orders logged panels in the system section without moving system charts', () => {
		const { panels, sections } = metricSections(
			['system/a/deep', 'system/b'],
			['system.cpu'],
			new Set(),
			() => 1
		);
		expect(sections.at(-1)!.panels.map((p) => panels[p].id)).toEqual([
			'system/b',
			'system/a/deep',
			'system:cpu'
		]);
	});

	it('puts system metrics last, even after a logged system/ prefix', () => {
		const { sections } = metricSections(['system/step_time', 'zeta/x'], ['system.cpu']);
		expect(sections).toEqual([
			{ key: 'zeta', panels: [1] },
			{ key: 'system', panels: [0, 2] }
		]);
	});

	it('groups system metrics into one chart per measure, a line per device', () => {
		const { metrics, panels, sections } = metricSections(
			['loss'],
			['system.gpu.1.gpu', 'system.gpu.0.gpu', 'system.gpu.0.powerWatts', 'system.memory']
		);
		// Metrics keep stream order, as series slots are laid out.
		expect(metrics.map((m) => m.key)).toEqual([
			'loss',
			'system.gpu.1.gpu',
			'system.gpu.0.gpu',
			'system.gpu.0.powerWatts',
			'system.memory'
		]);
		expect(panels.slice(1).map((p) => [p.id, p.title, p.metrics])).toEqual([
			['system:gpu.gpu', 'GPU Utilization (%)', [2, 1]],
			['system:gpu.powerWatts', 'GPU Power Usage (W)', [3]],
			['system:memory_percent', 'System Memory Utilization (%)', [4]]
		]);
		expect(panels[1]).toMatchObject({ section: 'system', stream: 'system', format: 'pct' });
		expect(metrics[2]).toMatchObject({ label: 'GPU 0 Utilization (%)', format: 'pct' });
		expect(sections).toEqual([
			{ key: 'charts', panels: [0] },
			{ key: 'system', panels: [1, 2, 3] }
		]);
	});
});

describe('curves read after the page (D238, D239)', () => {
	const RUNS = [
		{ id: 'a', name: 'run-a', state: 'running', ordinal: 2, lines: 3, system_lines: 0 },
		{ id: 'b', name: 'run-b', state: 'finished', ordinal: 1, lines: 3, system_lines: 0 }
	];

	it('loads missing literal columns once, aligns rows by ID and preserves concurrent live values', async () => {
		const data = decodeWorkspace(
			encode({
				runs: RUNS,
				columns: [{ key: 'config.x[1]', kind: 'num' }],
				metrics: [],
				series: [],
				numeric: {},
				text: {},
				extra: { layout: 'table' }
			}),
			QUERY
		);
		let resolve!: (r: Response) => void;
		let count = 0;
		const fetchFn: typeof fetch = async (url, init) => {
			count++;
			expect(String(url)).toMatch(/\/groups\/42\/runs\/query$/);
			expect(JSON.parse(String(init?.body))).toMatchObject({
				literal_columns: true,
				columns: ['config.x[1]'],
				filter: { name: { $in: ['a', 'b'] } }
			});
			return new Promise<Response>((done) => {
				resolve = done;
			});
		};
		const a = loadColumns(fetchFn, data, [0], 42);
		const b = loadColumns(fetchFn, data, [0], 42);
		rememberCell(data.page, 0, 0, 12);
		resolve(Response.json({ ids: ['b', 'a'], data: { 'config.x[1]': [3, 4] } }));
		await Promise.all([a, b]);
		await loadColumns(fetchFn, data, [0], 42);
		expect(count).toBe(1);
		expect(Array.from(data.page.num[0]!)).toEqual([12, 3]);
		releasePageReads(data.page);
	});
	const AXES = { keys: ['_runtime'], system: [], curves: [] as ([number[], number[]] | null)[] };
	// The page as rendered: a's curves only; b's are pending, and only b logs `extra`.
	const partial = () =>
		decodeWorkspace(
			encode({
				runs: RUNS,
				columns: [{ key: 'state', kind: 'state' }],
				metrics: ['extra', 'loss'],
				numeric: {},
				text: { 0: ['running', 'finished'] },
				series: [null, { y: [3, 2, 1], x: [0, 1, 2] }, null, null],
				axes: {
					...AXES,
					curves: [
						[
							[0, 2],
							[0, 20]
						],
						null
					]
				},
				extra: { pending: ['b'], metric_runs: [1, 2] }
			}),
			QUERY
		);
	// Flock's curves of b alone: its own metric order, no columns.
	const rest = () =>
		decodeWorkspace(
			encode({
				runs: [RUNS[1]],
				columns: [],
				metrics: ['extra', 'loss'],
				numeric: {},
				text: {},
				series: [
					{ y: [7, 8], x: [0, 2] },
					{ y: [9, 8, 7], x: [0, 1, 2] }
				],
				axes: {
					...AXES,
					curves: [
						[
							[0, 2],
							[0, 40]
						]
					]
				}
			}),
			QUERY
		);

	it('reads the pending runs, and charts metrics only they log', () => {
		const { meta, page } = partial();
		expect(page.pending).toEqual(['b']);
		expect(page.points).toBe(500);
		expect(meta.panels.map((p) => p.id)).toContain('extra');
	});

	it('adds the curves by run and metric key, and says which keys changed', () => {
		const { meta, page } = partial();
		const touched = mergeCurves(meta, page, rest());
		expect([...touched].sort()).toEqual(['_runtime', 'extra', 'loss']);
		const at = (r: number, key: string) =>
			page.series[r * page.metricCount + meta.metrics.findIndex((m) => m.key === key)];
		expect([...at(1, 'loss')!.y]).toEqual([9, 8, 7]);
		expect([...at(1, 'extra')!.x]).toEqual([0, 2]);
		expect([...at(0, 'loss')!.y]).toEqual([3, 2, 1]); // a's untouched
		expect([...page.axes[1].history.get('_runtime')!.y]).toEqual([0, 40]);
	});

	it("keeps a run's live points after its fetched ones", () => {
		const { meta, page } = partial();
		const m = meta.metrics.findIndex((x) => x.key === 'loss');
		const slot = page.metricCount + m;
		page.series[slot] = new Series(new Float32Array([6]), new Float64Array([3]));
		mergeCurves(meta, page, rest());
		expect([...page.series[slot]!.x]).toEqual([0, 1, 2, 3]);
		expect([...page.series[slot]!.y]).toEqual([9, 8, 7, 6]);
	});
});

describe('system metrics read apart (D241, D242)', () => {
	const RUNS = [
		{ id: 'a', name: 'run-a', state: 'running', ordinal: 2, lines: 3, system_lines: 2 },
		{ id: 'b', name: 'run-b', state: 'finished', ordinal: 1, lines: 3, system_lines: 2 }
	];

	it('names system metrics without their curves', () => {
		const { meta, page } = decodeWorkspace(
			encode({
				runs: RUNS,
				columns: [],
				metrics: ['loss'],
				systemMetrics: ['system.cpu'],
				numeric: {},
				text: {},
				// Logged slots only: one per run.
				series: [
					{ y: [3, 2], x: [0, 1] },
					{ y: [5, 4], x: [0, 1] }
				],
				extra: { system_curves: false }
			}),
			QUERY
		);
		expect(page.systemPending).toBe(true);
		expect(page.metricCount).toBe(2);
		expect([...page.series[0]!.y]).toEqual([3, 2]);
		expect([...page.series[2]!.y]).toEqual([5, 4]);
		expect(page.series[1]).toBeNull();
		expect(meta.sections.at(-1)?.key).toBe('system');
	});

	it("reads a system metric's f32 runtimes from its base", () => {
		const { meta, page } = decodeWorkspace(
			encode({
				runs: [RUNS[0]],
				columns: [],
				metrics: [],
				systemMetrics: ['system.cpu'],
				numeric: {},
				text: {},
				series: [{ y: [10, 20, 30], sysX: { base: 1_000_000.25, offsets: [0, 1.5, 3.125] } }],
				extra: { system_curves: true }
			}),
			QUERY
		);
		expect(page.systemPending).toBe(false);
		expect([...page.series[0]!.x]).toEqual([1_000_000.25, 1_000_001.75, 1_000_003.375]);
		// Merged into a page that named it, by key.
		const named = decodeWorkspace(
			encode({
				runs: RUNS,
				columns: [],
				metrics: ['loss'],
				systemMetrics: ['system.cpu'],
				numeric: {},
				text: {},
				series: [null, null],
				extra: { system_curves: false }
			}),
			QUERY
		);
		expect([...mergeCurves(named.meta, named.page, { meta, page })]).toEqual(['system.cpu']);
		expect([...named.page.series[1]!.y]).toEqual([10, 20, 30]);
	});
});

describe('whole steps as u32 offsets (D243)', () => {
	it("reads a logged metric's steps from its base, beside f64 and system x values", () => {
		const { page } = decodeWorkspace(
			encode({
				runs: [
					{ id: 'a', name: 'run-a', state: 'finished', ordinal: 1, lines: 3, system_lines: 2 }
				],
				columns: [],
				metrics: ['eval/acc', 'loss'],
				systemMetrics: ['system.cpu'],
				numeric: {},
				text: {},
				series: [
					{ y: [0.5, 0.75, 0.875], stepX: { base: 5_000_000_000, offsets: [0, 3, 4_000_000_000] } },
					{ y: [3, 2], x: [0.5, 7.25] },
					{ y: [10, 20], sysX: { base: 100, offsets: [0, 1.5] } }
				],
				extra: { system_curves: true }
			}),
			QUERY
		);
		expect([...page.series[0]!.x]).toEqual([5_000_000_000, 5_000_000_003, 9_000_000_000]);
		expect([...page.series[0]!.y]).toEqual([0.5, 0.75, 0.875]);
		expect([...page.series[1]!.x]).toEqual([0.5, 7.25]);
		expect([...page.series[2]!.x]).toEqual([100, 101.5]);
	});
});

describe('envelopes of sampled curves (D248)', () => {
	const run = { id: 'a', name: 'a', state: 'finished', ordinal: 0, lines: 9, system_lines: 0 };
	const snap = (axes?: boolean) =>
		encode({
			runs: [run],
			columns: [],
			metrics: ['loss', 'acc'],
			numeric: {},
			text: {},
			series: [
				{
					y: [1, 1, 1],
					regular: { raw: 9, x0: 0, dx: 1 },
					env: { lo: [1, 0.5, 1], hi: [1, 40, 1] }
				},
				{ y: [2, 3], x: [0, 8] }
			],
			...(axes && {
				axes: {
					keys: ['_runtime'],
					system: [],
					curves: [
						[
							[0, 8],
							[0, 4]
						]
					]
				}
			})
		});

	for (const axes of [false, true]) {
		it(`reads each point's least and greatest row value${axes ? ', after the mappings' : ''}`, () => {
			const { page } = decodeWorkspace(snap(axes), QUERY);
			const [loss, acc] = page.series;
			expect(Array.from(loss!.envelope!.hi)).toEqual([1, 40, 1]);
			expect(Array.from(loss!.envelope!.lo)).toEqual([1, 0.5, 1]);
			expect([loss!.min, loss!.max]).toEqual([0.5, 40]); // the chart fits the spike
			expect(acc!.envelope).toBeNull(); // sent whole
			if (axes) expect(Array.from(page.axes[0].history.get('_runtime')!.y)).toEqual([0, 4]);
		});
	}
});
