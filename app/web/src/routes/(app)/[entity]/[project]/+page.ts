import { isHttpError, redirect } from '@sveltejs/kit';
import { browser } from '$app/env';
import { loadRunPage } from '#lib/data/cache.ts';
import { rememberFilters } from '#lib/workspace/remembered.ts';
import { applyRunQuery, lastSize, loginHref, readRunQuery } from '#lib/workspace/url.ts';
import type { PageLoad } from './$types';

// One request per page: Flock snapshot carries the column schema, the runs and their
// curves together, so nothing waits on anything else. Only `page`, `sort`, `order`, `size`, `q`
// and `filters` are read, so SvelteKit re-runs this load for those params alone; view switches and full-screen panels
// (`view`, `panel`) are free navigations.
export const load: PageLoad = async ({ fetch, params, url, parent }) => {
	// Arriving at a project left filtered: back to its filters, before loading it unfiltered.
	// The server can't know them; the page brings them back once it's hydrated.
	if (browser) {
		const filters = rememberFilters(params.entity, params.project, url.searchParams);
		if (filters) {
			const search = new URLSearchParams(url.search);
			search.set('filters', filters);
			search.delete('page');
			redirect(307, `${url.pathname}?${search}`);
		}
	}
	// At the page size picked last, on any project, unless the URL says another.
	const query = readRunQuery(url.searchParams, lastSize((await parent()).shell.pageSize));
	const { meta, page } = await loadRunPage(fetch, params.entity, params.project, query).catch(
		async (err: unknown) => {
			// The session ended since the page was opened: sign in, then come back here. Signed
			// out, a missing project may be a private one (D116): the same.
			if (isHttpError(err, 401) || (isHttpError(err, 404) && !(await parent()).user))
				redirect(307, loginHref(url));
			throw err;
		}
	);
	if (!page.runs.length && query.page > 1) {
		// Past the end (e.g. an old link after runs were deleted): go to the last page.
		const search = new URLSearchParams(url.search);
		applyRunQuery(search, { ...query, page: Math.max(1, Math.ceil(page.total / query.size)) });
		redirect(307, `${url.pathname}?${search}`);
	}
	return { meta, runs: page };
};
