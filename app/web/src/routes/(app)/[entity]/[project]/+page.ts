import { isHttpError, redirect } from '@sveltejs/kit';
import { browser } from '$app/env';
import { loadRunPage, takeProjectView } from '#lib/data/cache.ts';
import { isProjectView, lastView } from '#lib/workspace/project-view.svelte.ts';
import { rememberFilters } from '#lib/workspace/remembered.ts';
import { applyRunQuery, lastSize, loginHref, readRunQuery } from '#lib/workspace/url.ts';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ data, fetch, params, url, parent }) => {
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
	const query = readRunQuery(url.searchParams, lastSize(data.pageSize));
	const explicit = url.searchParams.get('view');
	const evals = url.searchParams.get('preset') === 'evals';
	const view = isProjectView(explicit) ? explicit : evals ? 'table' : lastView(data.projectView);
	const layout =
		view !== 'table' || url.searchParams.has('panel') ? 'charts' : evals ? 'evals' : 'table';
	const shared = browser ? takeProjectView(url, data.viewer) : undefined;
	const { meta, page } = await (
		shared ??
		loadRunPage(fetch, params.entity, params.project, query, null, layout, data.viewer, true)
	).catch(async (err: unknown) => {
		// The session ended since the page was opened: sign in, then come back here. Signed
		// out, a missing project may be a private one (D116): the same.
		if (isHttpError(err, 401) || (isHttpError(err, 404) && !(await parent()).user))
			redirect(307, loginHref(url));
		throw err;
	});
	if (!page.runs.length && query.page > 1) {
		// Past the end (e.g. an old link after runs were deleted): go to the last page.
		const search = new URLSearchParams(url.search);
		applyRunQuery(search, { ...query, page: Math.max(1, Math.ceil(page.total / query.size)) });
		redirect(307, `${url.pathname}?${search}`);
	}
	const chartUI = page.layout === 'charts' ? await import('#lib/components/chart-view.ts') : null;
	return { meta, runs: page, chartUI, viewer: data.viewer };
};
