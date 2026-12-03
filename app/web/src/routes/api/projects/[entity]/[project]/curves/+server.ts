import { projectPath } from '#lib/server/flock.ts';
import { relayCurves } from '#lib/server/snapshot.ts';
import type { RequestHandler } from './$types';

/** Some of the project's runs' curves, which a page read with `inline` left out (D239). */
export const GET: RequestHandler = ({ params, url }) =>
	relayCurves(`${projectPath(params.entity, params.project)}/workspace`, url);
