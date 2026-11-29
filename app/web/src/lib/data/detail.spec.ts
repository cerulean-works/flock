import { describe, expect, it } from 'vitest';
import { Series } from '#lib/chart/series.ts';
import type { ProjectMeta, RunPage, WorkspaceData } from '#lib/types.ts';
import { mergeFiner, withZoomed } from './detail.ts';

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
