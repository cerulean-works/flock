import { beforeEach, describe, expect, it, vi } from 'vitest';

const asked: string[] = [];
vi.mock('./flock.ts', () => ({
	flock: vi.fn(async (path: string) => {
		asked.push(path);
		return new Response(new Uint8Array([1, 2, 3]));
	})
}));

const { relayCurves } = await import('./snapshot.ts');

describe('relaying curves', () => {
	beforeEach(() => {
		asked.length = 0;
	});

	it('passes on the pending, system and zoomed range reads, and nothing else', async () => {
		const url = new URL(
			'http://ui.test/api/projects/acme/bert/curves?runs=a,b&keys=loss&points=0' +
				'&system=true&history=false&system_points=100&x_min=10&x_max=20&other=1'
		);
		const res = await relayCurves('/api/v1/projects/acme/bert/workspace', url);
		expect(new Uint8Array(await res.arrayBuffer())).toEqual(new Uint8Array([1, 2, 3]));
		const sent = new URL(asked[0], 'http://flock.test').searchParams;
		expect(Object.fromEntries(sent)).toEqual({
			runs: 'a,b',
			points: '0',
			system: 'true',
			history: 'false',
			keys: 'loss',
			system_points: '100',
			x_min: '10',
			x_max: '20'
		});
	});
});
