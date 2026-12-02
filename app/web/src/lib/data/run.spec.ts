import { describe, expect, it } from 'vitest';
import type { RunDetail, RunHistory } from '#lib/types.ts';
import { pairWorkspace, runWorkspace, toSeries } from './run.ts';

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
		history_line_count: 5000,
		system_line_count: 0
	}) as unknown as RunDetail;

/** 5,000 lines read at 3 points, as `max_points=3` sends them: a spike to 9 and a dip to -4. */
const sampled: RunHistory = {
	x: '_step',
	series: {
		loss: { x: [0, 2500, 4999], y: [1, 1, null], lo: [1, -4, null], hi: [9, 1, null] },
		acc: { x: [0, 1], y: [0.5, 0.6] }
	}
};
const none: RunHistory = { x: '_runtime', series: {} };

describe('history curves as chart lines (D248)', () => {
	it('carries a sampled curve envelope', () => {
		const s = toSeries(sampled.series.loss);
		expect(Array.from(s.y)).toEqual([1, 1, NaN]);
		expect(Array.from(s.envelope!.lo)).toEqual([1, -4, NaN]);
		expect(Array.from(s.envelope!.hi)).toEqual([9, 1, NaN]);
		// The chart fits the spike and the dip.
		expect([s.min, s.max]).toEqual([-4, 9]);
	});

	it('leaves a curve sent whole without one', () => {
		const s = toSeries(sampled.series.acc);
		expect(s.envelope).toBeNull();
		expect([s.min, s.max]).toEqual([0.5, 0.6000000238418579]);
	});

	it('keeps it on the run page, and appends live points after it', () => {
		const { page } = runWorkspace(run('r'), sampled, none, 0);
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
			{ run: run('a'), history: sampled, system: none },
			{ run: run('b'), history: sampled, system: none },
			0
		);
		const envelopes = data.page.series.map((s) => s?.envelope?.lo[1] ?? null);
		expect(envelopes).toEqual([null, -4, null, -4]);
	});
});
