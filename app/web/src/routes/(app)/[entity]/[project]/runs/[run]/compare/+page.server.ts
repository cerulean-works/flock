import { redirect } from '@sveltejs/kit';
import { compareHref } from '#lib/evals.ts';
import type { PageServerLoad } from './$types';

/** Compare moved to the org's Evals (E26): a link from before still opens the pair there. */
export const load: PageServerLoad = ({ params, url }) => {
	const query = new URLSearchParams(url.searchParams);
	const other = query.get('with') ?? '';
	query.delete('with');
	const page = compareHref(params.entity, params.project, params.run, other);
	const rest = query.toString();
	redirect(308, rest ? `${page}${page.includes('?') ? '&' : '?'}${rest}` : page);
};
