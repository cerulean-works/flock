import { error } from '@sveltejs/kit';
import { t } from '#lib/i18n/index.ts';
import { flockAnswer } from '#lib/server/flock.ts';
import type { Board } from '#lib/leaderboard.ts';
import type { PageServerLoad } from './$types';

/**
 * The org's leaderboard (035): its pinned runs, eval and training alike, ranked by Flock in one
 * request (E12), or with `?board=` one of its named boards (041). The org's own page also reads
 * each named board, for the short tables above its own. The page draws each row's cells alone, so
 * it asks for no board's `values`, every score of every run. Members only: anyone else gets the
 * org's 404.
 */
export const load: PageServerLoad = async ({ params, url }) => {
	const board = url.searchParams.get('board');
	const base = `/api/v1/orgs/${encodeURIComponent(params.org)}/leaderboard?values=false`;
	const named = (name: string) => `${base}&board=${encodeURIComponent(name)}`;
	const res = await flockAnswer(board ? named(board) : base);
	// A 404's message stays English: the error page reads what's missing from it (not-found.ts).
	if (res.status === 404)
		error(404, board ? `leaderboard ${board} not found` : `organization ${params.org} not found`);
	if (!res.ok) error(res.status as 500, t('evals.flockResponded', { status: res.status }));
	const answer = (await res.json()) as Board;
	// A board deleted between the two reads is left out.
	const others = board
		? []
		: await Promise.all(
				answer.boards.map(async (each) => {
					const one = await flockAnswer(named(each.name));
					return one.ok ? ((await one.json()) as Board) : null;
				})
			);
	return { org: params.org, board: answer, groups: others.filter((each) => each !== null) };
};
