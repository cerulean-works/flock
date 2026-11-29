import { describe, expect, it, vi } from 'vitest';
import { Series } from '#lib/chart/series.ts';
import type { ProjectMeta, RunPage, WorkspaceData } from '#lib/types.ts';
import { CurveDetail, mergeFiner, withZoomed } from './detail.ts';

const regular = (y: number[], raw: number, env?: { lo: number[]; hi: number[] }) =>
	new Series(
		Float32Array.from(y),
		null,
		{ x0: 0, dx: 1, raw },
		env ? { lo: Float32Array.from(env.lo), hi: Float32Array.from(env.hi) } : null
	);

const explicit = (x: number[], y: number[]) =>
	new Series(Float32Array.from(y), Float64Array.from(x));

const meta = { metrics: [{ key: 'loss', stream: 'history' }] } as unknown as ProjectMeta;

function pageWith(series: Series | null): RunPage {
	return { runs: [{ id: 'a' }], metricCount: 1, series: [series] } as unknown as RunPage;
}

function fetched(series: Series): WorkspaceData {
	return {
		meta: { metrics: [{ key: 'loss', stream: 'history' }] },
		page: { runs: [{ id: 'a' }], metricCount: 1, series: [series] }
	} as unknown as WorkspaceData;
}

describe('finer curves (D249, D250)', () => {
	it('replaces a coarser series, keeping points logged live after it', () => {
		const page = pageWith(regular([5, 3, 1], 101)); // steps 0, 50, 100
		page.series[0]!.append([101, 102], [0.5, 0.25]);
		const finer = regular(
			Array.from({ length: 11 }, (_, i) => 10 - i),
			101
		); // steps 0, 10 … 100
		expect(mergeFiner(meta, page, fetched(finer))).toEqual(new Set(['loss']));
		const s = page.series[0]!;
		expect(s.n).toBe(13);
		expect(s.stepAt(1)).toBe(10);
		expect(Array.from(s.x.slice(-2))).toEqual([101, 102]);
	});

	it('leaves a series with as many points or more, as a run read at every point', () => {
		const full = explicit(
			Array.from({ length: 101 }, (_, i) => i),
			Array.from({ length: 101 }, (_, i) => i)
		);
		const page = pageWith(full);
		expect(mergeFiner(meta, page, fetched(regular([1, 2, 3], 101)))).toEqual(new Set());
		expect(page.series[0]).toBe(full);
	});

	it('fills a slot the page had no series in', () => {
		const page = pageWith(null);
		mergeFiner(meta, page, fetched(regular([1, 2], 2)));
		expect(page.series[0]!.n).toBe(2);
	});
});

describe('a zoomed panel’s curves (D249)', () => {
	it('puts the points read for the range in place of the page’s there', () => {
		// The page: every 10th step of 0..100, with a spike's envelope at 50.
		const base = regular(
			Array.from({ length: 11 }, () => 1),
			101,
			{
				lo: Array.from({ length: 11 }, () => 1),
				hi: Array.from({ length: 11 }, (_, i) => (i === 5 ? 9 : 1))
			}
		);
		const part = explicit([40, 45, 50, 55, 60], [2, 2, 9, 2, 2]);
		const s = withZoomed(base, part, 40, 60);
		expect(Array.from(s.x)).toEqual([0, 10, 20, 30, 40, 45, 50, 55, 60, 70, 80, 90, 100]);
		expect(Array.from(s.y)).toEqual([1, 1, 1, 1, 2, 2, 9, 2, 2, 1, 1, 1, 1]);
		// The page's envelope outside the range; the read points stand for themselves.
		expect(s.envelope!.hi[6]).toBe(9);
		expect(s.envelope!.hi[4]).toBe(2);
		expect(withZoomed(base, part, 40, 60)).toBe(s); // memoised
		base.append([110], [1]);
		expect(withZoomed(base, part, 40, 60)).not.toBe(s); // until the page's line grows
	});
});

describe('refining panels (D250)', () => {
	/** A snapshot with no runs: what the fake Flock answers. */
	function empty(): ArrayBuffer {
		const header = new TextEncoder().encode(
			JSON.stringify({
				entity: 'acme',
				project: 'bert',
				now: 0,
				total: 0,
				active: 0,
				runs: [],
				columns: [],
				metrics: [],
				system_metrics: [],
				numeric: [],
				text: {},
				x_len: 0,
				y_len: 0
			})
		);
		const buf = new ArrayBuffer((8 + header.length + 7) & ~7);
		const view = new DataView(buf);
		view.setUint32(0, 0x324b4c46, true);
		view.setUint32(4, header.length, true);
		new Uint8Array(buf, 8).set(header);
		return buf;
	}

	it('reads only the runs the charts plot, and those shown later when they are', async () => {
		const asked: string[][] = [];
		vi.stubGlobal(
			'fetch',
			vi.fn(async (input: string) => {
				asked.push(new URL(input, 'http://ui.test').searchParams.get('runs')!.split(','));
				return new Response(empty());
			})
		);
		const view = { id: 'loss', stream: 'history', metrics: [0] };
		const ws = {
			lines: [{ row: 0, rows: [0] }],
			panels: [view],
			metricVersion: new Map()
		};
		const page = {
			runs: [{ id: 'a' }, { id: 'b' }, { id: 'c' }],
			metricCount: 1,
			series: [null, null, null],
			points: 215,
			query: {}
		};
		const detail = new CurveDetail(
			ws as never,
			{ entity: 'acme', project: 'bert', metrics: [{ key: 'loss', stream: 'history' }] } as never,
			page as never
		);
		detail.ready();
		await vi.waitFor(() => expect(asked).toEqual([['a']]));
		ws.lines = [
			{ row: 0, rows: [0] },
			{ row: 2, rows: [2] }
		]; // c shown too
		detail.plottedChanged();
		await vi.waitFor(() => expect(asked).toEqual([['a'], ['c']]));
		detail.refine(view as never); // on screen again: nothing new to read
		await new Promise((r) => setTimeout(r, 20));
		expect(asked).toHaveLength(2);
		vi.unstubAllGlobals();
	});
});
