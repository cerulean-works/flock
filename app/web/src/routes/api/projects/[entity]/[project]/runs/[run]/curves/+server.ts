import { flock, projectPath } from '#lib/server/flock.ts';
import type { RequestHandler } from './$types';

export const GET: RequestHandler = async ({ params, url }) => {
	const path = `${projectPath(params.entity, params.project)}/runs/${encodeURIComponent(params.run)}/curves`;
	const res = await flock(`${path}${url.search}`);
	return new Response(res.body, {
		status: res.status,
		headers: { 'content-type': 'application/octet-stream', 'cache-control': 'no-store' }
	});
};
