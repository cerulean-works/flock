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
export function encode(opts: {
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
