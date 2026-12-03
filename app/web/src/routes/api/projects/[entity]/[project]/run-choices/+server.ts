import { json } from '@sveltejs/kit';
import { flock, projectPath } from '#lib/server/flock.ts';
import { flockFilter } from '#lib/workspace/filters.ts';
import { CHOICES, rankChoices, reachesOut } from '#lib/run-choices.ts';
import { orgChoices } from '#lib/server/run-choices.ts';
import type { RunChoice } from '#lib/types.ts';
import type { RequestHandler } from './$types';

/**
 * Runs to compare with, any job type: the project's newest, searched by name and id as the runs
 * table does (`?q=`). From three letters on, Flock's org-wide search ranks every project's runs
 * in one list, this project's first among equals (E17).
 */
export const GET: RequestHandler = async ({ params, url }) => {
	const q = url.searchParams.get('q') ?? '';
	const { entity, project } = params;
	const search = flockFilter(q, []);

	const runsOf = async (e: string, p: string, limit: number): Promise<RunChoice[]> => {
		const res = await flock(`${projectPath(e, p)}/runs/query`, {
			method: 'POST',
			headers: { 'content-type': 'application/json' },
			body: JSON.stringify({
				...(search ? { filter: search } : {}),
				sort: ['-created_at'],
				limit,
				columns: ['display_name', 'created_at', 'state', 'job_type', 'config.model']
			})
		});
		if (!res.ok) return [];
		const page = (await res.json()) as { ids: string[]; data: Record<string, unknown[]> };
		return page.ids.map((id, i) => ({
			entity: e,
			project: p,
			id,
			display_name: (page.data.display_name?.[i] as string | null) ?? null,
			created_at: page.data.created_at?.[i] as number,
			state: page.data.state?.[i] as string,
			job_type: (page.data.job_type?.[i] as string | null) ?? null,
			model: (page.data['config.model']?.[i] as string | null) ?? null
		}));
	};

	if (reachesOut(q)) {
		const runs = await orgChoices(flock, entity, q, { entity, project });
		return json({ runs }, { headers: { 'cache-control': 'no-store' } });
	}
	const runs = rankChoices(q, { entity, project }, await runsOf(entity, project, CHOICES));
	return json({ runs }, { headers: { 'cache-control': 'no-store' } });
};
