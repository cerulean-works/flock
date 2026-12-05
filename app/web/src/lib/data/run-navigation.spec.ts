import { afterEach, expect, it, vi } from 'vitest';
import { openingCurveUrl, preloadRunCurves, takeRunCurves } from './run-navigation.ts';

afterEach(() => vi.unstubAllGlobals());

it('shares one request between a click and its page, then reads fresh on invalidation', async () => {
	const url = openingCurveUrl('org', 'a/b', 'r ?');
	expect(url).toBe(
		'/api/projects/org/a%2Fb/runs/r%20%3F/curves?max_points=2000&finished_only=true'
	);
	const native = vi.fn(async () => new Response('curves'));
	const load = vi.fn(async () => new Response('fresh'));
	vi.stubGlobal('fetch', native);
	const nav = Promise.withResolvers<void>();
	preloadRunCurves(url, nav.promise);
	expect(await (await takeRunCurves(url, load)).text()).toBe('curves');
	nav.resolve();
	await nav.promise;
	expect(native).toHaveBeenCalledTimes(1);
	expect(load).not.toHaveBeenCalled();
	expect(await (await takeRunCurves(url, load)).text()).toBe('fresh');
});

it('avoids a second read after a hover and aborts a discarded navigation', async () => {
	const native = vi.fn<typeof fetch>().mockResolvedValue(new Response());
	vi.stubGlobal('fetch', native);
	await takeRunCurves('/hover', async () => new Response());
	preloadRunCurves('/hover', Promise.resolve());
	expect(native).not.toHaveBeenCalled();
	const nav = Promise.withResolvers<void>();
	preloadRunCurves('/discard', nav.promise);
	const signal = native.mock.calls[0][1]?.signal;
	nav.reject(new Error('cancelled'));
	await nav.promise.catch(() => {});
	expect(signal?.aborted).toBe(true);
	const load = vi.fn(async () => new Response());
	await takeRunCurves('/discard', load);
	expect(load).toHaveBeenCalledOnce();
});
