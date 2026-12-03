import { projectUrl } from '#lib/data/cache.ts';
import { RUN_POINTS } from '#lib/data/run.ts';
import { base64ToBytes } from '#lib/utils.ts';
import { error } from '@sveltejs/kit';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ data, fetch, params }) => {
	const { inlineCurves, ...detail } = data;
	if (inlineCurves !== null) return { ...detail, history: base64ToBytes(inlineCurves).buffer };
	const path = `${projectUrl(params.entity, params.project)}/runs/${encodeURIComponent(params.run)}`;
	const res = await fetch(`${path}/curves?max_points=${RUN_POINTS}`);
	if (!res.ok) error(res.status as 400, 'Could not read run curves');
	return { ...detail, history: await res.arrayBuffer() };
};
