import { json } from '@sveltejs/kit';
import { flock } from '#lib/server/flock.ts';
import { orgChoices } from '#lib/server/run-choices.ts';
import type { RequestHandler } from './$types';

/** Runs to compare or pin from anywhere in the org (`?q=`), as Flock's run search ranks them. */
export const GET: RequestHandler = async ({ params, url }) =>
	json(
		{ runs: await orgChoices(flock, params.org, url.searchParams.get('q') ?? '') },
		{ headers: { 'cache-control': 'no-store' } }
	);
