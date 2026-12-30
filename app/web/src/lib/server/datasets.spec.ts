import { beforeEach, describe, expect, it, vi } from 'vitest';

const flockAnswer = vi.hoisted(() => vi.fn());
vi.mock('./flock.ts', () => ({ flock: vi.fn(), flockAnswer }));
vi.mock('./auth.ts', () => ({ authConfig: vi.fn() }));

import { relayAnswer } from './datasets.ts';

describe('relayAnswer', () => {
	beforeEach(() => flockAnswer.mockReset().mockResolvedValue(Response.json({})));

	/** The signal Flock's request got, once the browser of a `method` request has left. */
	async function afterLeaving(method: string): Promise<AbortSignal | undefined> {
		const browser = new AbortController();
		const body = method === 'GET' ? undefined : '{}';
		const init = { method, body, signal: browser.signal };
		await relayAnswer('/api/v1/x', new Request('http://flock.test/api/x', init));
		browser.abort();
		return flockAnswer.mock.calls[0][1].signal;
	}

	it('ends a read when the browser leaves', async () => {
		expect((await afterLeaving('GET'))?.aborted).toBe(true);
	});

	it('lets a change go through', async () => {
		expect(await afterLeaving('POST')).toBeUndefined();
	});
});
