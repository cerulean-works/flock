import { error } from '@sveltejs/kit';
import { t } from '#lib/i18n/index.ts';
import { flockAnswer } from '#lib/server/flock.ts';
import type { RequestHandler } from './$types';

/**
 * The org leaderboard's routes the browser may reach (035): the board itself (no `op`), its pins
 * (`runs`, and `runs/{project}/{run}` to pin or unpin), its headline columns (`suites`) and its
 * named boards (`boards/{name}`, 041). `?board=` passes through: it names the board a pin is for.
 */
const ROUTES = /^(|runs|runs\/[^/]+\/[^/]+|suites|boards\/[^/]+)$/;

const relay: RequestHandler = async ({ params, request, url }) => {
	if (!ROUTES.test(params.op)) error(404, t('evals.notFound'));
	const op = params.op.split('/').map(encodeURIComponent).join('/');
	const body =
		request.method === 'GET' || request.method === 'DELETE' ? undefined : await request.text();
	const res = await flockAnswer(
		`/api/v1/orgs/${encodeURIComponent(params.org)}/leaderboard${op ? `/${op}` : ''}${url.search}`,
		{
			method: request.method,
			...(body ? { body, headers: { 'content-type': 'application/json' } } : {})
		}
	);
	return new Response(res.status === 204 ? null : res.body, {
		status: res.status,
		headers: res.status === 204 ? {} : { 'content-type': 'application/json' }
	});
};

export const GET = relay;
export const PUT = relay;
export const DELETE = relay;
