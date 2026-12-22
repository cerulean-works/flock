import { describe, expect, it, vi } from 'vitest';
import { FEED } from '#lib/data/feed.svelte.ts';
import { load } from './+page.server.ts';

vi.mock('$app/navigation', () => ({ invalidate: vi.fn() }));

describe('Home load', () => {
	it('is reloaded by the feed poll, so new runs show and ended ones stop being live', async () => {
		const depends = vi.fn();
		await load({
			parent: async () => ({ shell: { org: null } }),
			url: new URL('http://flock.test/'),
			depends
		} as unknown as Parameters<typeof load>[0]);
		expect(depends).toHaveBeenCalledWith(FEED);
	});
});
