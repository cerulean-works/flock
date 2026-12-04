import { beforeEach, describe, expect, it, vi } from 'vitest';

const asked: string[] = [];
vi.mock('./flock.ts', () => ({
	flock: vi.fn(async (path: string) => {
		asked.push(path);
		return new Response(new Uint8Array([1, 2, 3]));
	})
}));

const { relayCurves, relaySnapshot } = await import('./snapshot.ts');
const { flock } = await import('./flock.ts');

it('validates project access and matches both metadata and projected cells before a 304', async () => {
	const url = new URL('http://ui.test/api/projects/acme/bert/runs?layout=table');
	const path = '/api/v1/projects/acme/bert/workspace';
	const response = (now: number, name: string, cell: number) => {
		const header = Buffer.from(JSON.stringify({ now, name }));
		const offset = Math.ceil((8 + header.length) / 8) * 8;
		const bytes = Buffer.alloc(offset + 8);
		bytes.write('FLK2');
		bytes.writeUInt32LE(header.length, 4);
		header.copy(bytes, 8);
		bytes.writeDoubleLE(cell, offset);
		return new Response(bytes);
	};
	const read = vi.mocked(flock);
	read.mockResolvedValueOnce(response(9, 'original', 1));
	const initial = await relaySnapshot(path, url, null);
	const tag = initial.headers.get('etag')!;
	expect(tag).toBeTruthy();
	read.mockResolvedValueOnce(response(10000, 'original', 1));
	expect((await relaySnapshot(path, url, tag)).status).toBe(304);
	read.mockResolvedValueOnce(response(10001, 'edited', 1));
	expect((await relaySnapshot(path, url, tag)).status).toBe(200);
	read.mockResolvedValueOnce(response(10002, 'original', 2));
	expect((await relaySnapshot(path, url, tag)).status).toBe(200);
	read.mockRejectedValueOnce(new Error('access revoked'));
	await expect(relaySnapshot(path, url, tag)).rejects.toThrow('access revoked');
});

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
