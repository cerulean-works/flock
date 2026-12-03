import { error } from '@sveltejs/kit';
import { flockAnswer } from '#lib/server/flock.ts';
import type { Board } from '#lib/leaderboard.ts';
import type { PageServerLoad } from './$types';

/**
 * The org's leaderboard (035): its pinned runs, eval and training alike, ranked by Flock in one
 * request (E12). Members only: anyone else gets the org's 404.
 */
export const load: PageServerLoad = async ({ params }) => {
	const res = await flockAnswer(`/api/v1/orgs/${encodeURIComponent(params.org)}/leaderboard`);
	if (res.status === 404) error(404, `organization ${params.org} not found`);
	if (!res.ok) error(res.status as 500, `Flock responded ${res.status}`);
	return { org: params.org, board: (await res.json()) as Board };
};
