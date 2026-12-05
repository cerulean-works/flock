import { openingCurveUrl, takeRunCurves } from '#lib/data/run-navigation.ts';
import { base64ToBytes } from '#lib/utils.ts';
import { error } from '@sveltejs/kit';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ data, fetch, params }) => {
	const { inlineCurves, ...detail } = data;
	if (inlineCurves !== undefined) {
		return {
			...detail,
			history: inlineCurves === null ? null : base64ToBytes(inlineCurves).buffer
		};
	}
	const res = await takeRunCurves(
		openingCurveUrl(params.entity, params.project, params.run),
		fetch
	);
	if (!res.ok) error(res.status as 400, 'Could not read run curves');
	return { ...detail, history: res.status === 204 ? null : await res.arrayBuffer() };
};
