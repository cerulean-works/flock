import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/** Flock's Canopy settings, changed per test; the modules read them on every call. */
const env = vi.hoisted(() => ({
	FLOCK_CANOPY_URL: undefined as string | undefined,
	FLOCK_CANOPY_PUBLIC_URL: undefined as string | undefined,
	FLOCK_CANOPY_ACCESS_ID: undefined as string | undefined,
	FLOCK_CANOPY_ACCESS_SECRET: undefined as string | undefined,
	FLOCK_CANOPY_BURN_PROJECT: undefined as string | undefined,
	FLOCK_CANOPY_BURN_TOKEN: undefined as string | undefined
}));
vi.mock('$app/env/private', () => ({
	get FLOCK_CANOPY_URL() {
		return env.FLOCK_CANOPY_URL;
	},
	get FLOCK_CANOPY_PUBLIC_URL() {
		return env.FLOCK_CANOPY_PUBLIC_URL;
	},
	get FLOCK_CANOPY_ACCESS_ID() {
		return env.FLOCK_CANOPY_ACCESS_ID;
	},
	get FLOCK_CANOPY_ACCESS_SECRET() {
		return env.FLOCK_CANOPY_ACCESS_SECRET;
	},
	get FLOCK_CANOPY_BURN_PROJECT() {
		return env.FLOCK_CANOPY_BURN_PROJECT;
	},
	get FLOCK_CANOPY_BURN_TOKEN() {
		return env.FLOCK_CANOPY_BURN_TOKEN;
	}
}));

/** Canopy's answers by path (as in its `/api/slurm` and `/api/burn` fixtures), trimmed. */
const ANSWERS: Record<string, unknown> = {
	'/api/slurm/utilization': {
		series: [
			{
				capacity: 8,
				current: 3,
				points: [
					{ t: '2026-12-05T10:05:00Z', allocated: 3 },
					{ t: '2026-12-05T10:00:00Z', allocated: 2 }
				]
			},
			{ capacity: 4, current: 1, points: [{ t: '2026-12-05T10:05:00Z', allocated: 1 }] }
		]
	},
	'/api/slurm/jobs': {
		data: { jobs: [{ state: 'RUNNING' }, { state: 'PENDING' }, { state: 'PENDING' }] }
	},
	'/api/burn/summary': {
		project: { id: 'ws-1', code: 'ACD', name: 'Lab' },
		generated_at: '2026-12-05T10:00:00Z',
		balance: 900,
		granted: 1000,
		valid_to: '2027-06-30',
		month: {
			month: '2026-12',
			spent: 100,
			by_service: {},
			by_member: [{ member: 'A', spent: 100 }]
		},
		runway: { per_day: 10, out: '2027-03-05' },
		// Canopy builds it from the address it was asked at: an internal one here.
		url: 'https://canopy:3000/burn?project=ws-1'
	}
};

/** Answers every request from ANSWERS by path (404 otherwise) and records them. */
function serve() {
	const fetch = vi.fn(async (input: string) => {
		const body = ANSWERS[new URL(input).pathname];
		return body ? Response.json(body) : new Response(null, { status: 404 });
	});
	vi.stubGlobal('fetch', fetch);
	return fetch;
}

const headersOf = (fetch: ReturnType<typeof serve>, i: number) =>
	new Headers((fetch.mock.calls[i] as unknown as [string, RequestInit])[1].headers);

beforeEach(() => {
	for (const key of Object.keys(env) as (keyof typeof env)[]) env[key] = undefined;
	// The credits reader caches per query: a fresh module per test.
	vi.resetModules();
});
afterEach(() => vi.unstubAllGlobals());

describe('without FLOCK_CANOPY_URL', () => {
	it('reads nothing, so Home leaves the tiles out as before', async () => {
		const fetch = serve();
		const { canopyConfigured } = await import('./canopy.ts');
		const { clusterGlance } = await import('./slurm.ts');
		const { creditsSummary } = await import('./credits.ts');
		expect(canopyConfigured()).toBe(false);
		expect(await clusterGlance()).toBeNull();
		expect(await creditsSummary()).toBeNull();
		expect(fetch).not.toHaveBeenCalled();
	});
});

describe('the cluster glance', () => {
	it("reads Canopy's Slurm API and opens its public /slurm page", async () => {
		env.FLOCK_CANOPY_URL = 'http://canopy:3000';
		env.FLOCK_CANOPY_PUBLIC_URL = 'https://canopy.example';
		const fetch = serve();
		const { clusterGlance } = await import('./slurm.ts');
		const glance = await clusterGlance();
		expect(fetch.mock.calls.map(([url]) => url).sort()).toEqual([
			'http://canopy:3000/api/slurm/jobs?cluster=all',
			'http://canopy:3000/api/slurm/utilization?cluster=all'
		]);
		expect(glance).toEqual({
			href: 'https://canopy.example/slurm',
			allocated: 4,
			capacity: 12,
			points: [
				{ x: Date.parse('2026-12-05T10:00:00Z') / 1000, y: 2 },
				{ x: Date.parse('2026-12-05T10:05:00Z') / 1000, y: 4 }
			],
			running: 1,
			pending: 2
		});
	});

	it('links to the address it reads when no public one is set', async () => {
		env.FLOCK_CANOPY_URL = 'https://canopy.example';
		serve();
		const { clusterGlance } = await import('./slurm.ts');
		expect((await clusterGlance())?.href).toBe('https://canopy.example/slurm');
	});

	it('sends the Access service token only when both halves are set', async () => {
		env.FLOCK_CANOPY_URL = 'https://canopy.example';
		env.FLOCK_CANOPY_ACCESS_ID = 'id';
		let fetch = serve();
		let { clusterGlance } = await import('./slurm.ts');
		await clusterGlance();
		expect(headersOf(fetch, 0).has('cf-access-client-id')).toBe(false);

		env.FLOCK_CANOPY_ACCESS_SECRET = 'secret';
		vi.resetModules();
		fetch = serve();
		({ clusterGlance } = await import('./slurm.ts'));
		await clusterGlance();
		expect(headersOf(fetch, 0).get('cf-access-client-id')).toBe('id');
		expect(headersOf(fetch, 0).get('cf-access-client-secret')).toBe('secret');
	});

	it('follows no redirect, so the Access token stays on Canopy', async () => {
		env.FLOCK_CANOPY_URL = 'https://canopy.example';
		const fetch = serve();
		const { clusterGlance } = await import('./slurm.ts');
		await clusterGlance();
		expect((fetch.mock.calls[0] as unknown as [string, RequestInit])[1].redirect).toBe('error');
	});

	it('is null when Canopy answers an error', async () => {
		env.FLOCK_CANOPY_URL = 'https://canopy.example';
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => new Response(null, { status: 503 }))
		);
		const { clusterGlance } = await import('./slurm.ts');
		expect(await clusterGlance()).toBeNull();
	});

	it("serves a minute-old glance as is, so Home's poll doesn't ask Canopy again", async () => {
		env.FLOCK_CANOPY_URL = 'https://canopy.example';
		const fetch = serve();
		const { clusterGlance } = await import('./slurm.ts');
		const [a, b] = await Promise.all([clusterGlance(), clusterGlance()]);
		expect(b).toBe(a);
		expect(await clusterGlance()).toBe(a);
		expect(fetch).toHaveBeenCalledTimes(2);

		vi.useFakeTimers({ now: Date.now() + 61_000, toFake: ['Date'] });
		await clusterGlance();
		vi.useRealTimers();
		expect(fetch).toHaveBeenCalledTimes(4);
	});

	it('asks again after a failed read', async () => {
		env.FLOCK_CANOPY_URL = 'https://canopy.example';
		const fetch = vi.fn(async () => new Response(null, { status: 503 }));
		vi.stubGlobal('fetch', fetch);
		const { clusterGlance } = await import('./slurm.ts');
		await clusterGlance();
		await clusterGlance();
		expect(fetch).toHaveBeenCalledTimes(4);
	});
});

describe('the credits summary', () => {
	it("reads Canopy's Burn summary with its project, token and Access token", async () => {
		env.FLOCK_CANOPY_URL = 'http://canopy:3000';
		env.FLOCK_CANOPY_ACCESS_ID = 'id';
		env.FLOCK_CANOPY_ACCESS_SECRET = 'secret';
		env.FLOCK_CANOPY_BURN_PROJECT = 'ws-1';
		env.FLOCK_CANOPY_BURN_TOKEN = 'burn';
		const fetch = serve();
		const { creditsSummary } = await import('./credits.ts');
		const credits = await creditsSummary('2026-12');
		expect(fetch.mock.calls[0][0]).toBe(
			'http://canopy:3000/api/burn/summary?project=ws-1&month=2026-12'
		);
		const headers = headersOf(fetch, 0);
		expect(headers.get('authorization')).toBe('Bearer burn');
		expect(headers.get('cf-access-client-id')).toBe('id');
		expect(credits?.balance).toBe(900);
	});

	it("opens Canopy's public /burn page, not the address Canopy was asked at", async () => {
		env.FLOCK_CANOPY_URL = 'http://canopy:3000';
		env.FLOCK_CANOPY_PUBLIC_URL = 'https://canopy.example';
		serve();
		const { creditsSummary } = await import('./credits.ts');
		expect((await creditsSummary())?.url).toBe('https://canopy.example/burn?project=ws-1');
	});

	it("keeps each member's spend on the server", async () => {
		env.FLOCK_CANOPY_URL = 'https://canopy.example';
		serve();
		const { creditsSummary } = await import('./credits.ts');
		expect((await creditsSummary())?.month).toEqual({
			month: '2026-12',
			spent: 100,
			by_service: {}
		});
	});

	it('asks with no query and no token when neither is set', async () => {
		env.FLOCK_CANOPY_URL = 'https://canopy.example';
		const fetch = serve();
		const { creditsSummary } = await import('./credits.ts');
		await creditsSummary();
		expect(fetch.mock.calls[0][0]).toBe('https://canopy.example/api/burn/summary');
		expect(headersOf(fetch, 0).has('authorization')).toBe(false);
	});
});
