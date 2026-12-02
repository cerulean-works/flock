import { error, isHttpError, redirect } from '@sveltejs/kit';
import { loadColumns } from '#lib/data/page-reads.ts';
import { loadRunPage } from '#lib/data/cache.ts';
import { GROUPS, groupsApi, loadCall, type GroupColumn, type GroupDetail } from '#lib/groups.ts';
import { lastSize, loginHref, readRunQuery } from '#lib/workspace/url.ts';
import type { PageLoad } from './$types';

/**
 * A group's page (D222): the group, a page of its runs as the Runs page reads them (the
 * workspace snapshot, searched, filtered, sorted and paged by the URL), and each config key's
 * kind (D218). Its primary columns are streamed, not awaited: they may take a model's turn,
 * and the table shows the Varies columns until they come. Read again when a group changes or
 * live events say values did (D228).
 */
export const load: PageLoad = async ({ data, fetch, params, url, parent, depends }) => {
	depends(GROUPS);
	const id = Number(params.group);
	if (!Number.isInteger(id) || id <= 0) error(404, 'Not found');
	const op = String(id);
	const signIn = async (err: unknown) => {
		// Signed out, a missing project may be a private one (D116): sign in, then come back.
		if (isHttpError(err, 401) || (isHttpError(err, 404) && !(await parent()).user))
			redirect(307, loginHref(url));
		throw err;
	};
	const primary = loadCall<{ keys: string[] }>(
		fetch,
		groupsApi(params.entity, params.project, `${op}/primary`)
	)
		.then((r) => (Array.isArray(r.keys) ? r.keys.filter((k) => typeof k === 'string') : null))
		.catch(() => null);
	// At the page size picked last, on any project, unless the URL says another.
	const query = readRunQuery(url.searchParams, lastSize(data.pageSize));
	const view = url.searchParams.get('view');
	const preset = url.searchParams.get('preset');
	const layout =
		view === 'charts' || view === 'visualize' || url.searchParams.has('panel')
			? 'charts'
			: preset === 'evals' || (view === 'table' && preset === null)
				? 'evals'
				: view === 'table'
					? 'table'
					: 'group';
	const [group, { meta, page }, columns] = await Promise.all([
		loadCall<GroupDetail>(fetch, groupsApi(params.entity, params.project, op)).catch(signIn),
		loadRunPage(fetch, params.entity, params.project, query, id, layout).catch(signIn),
		loadCall<{ columns: GroupColumn[] }>(
			fetch,
			groupsApi(params.entity, params.project, `${op}/columns`)
		)
			.then((r) => r.columns)
			.catch(() => null)
	]);
	// Grouping, averaging and best-by use these values even outside the viewport.
	const keys = new Set(
		columns?.filter((c) => c.kind === 'varies' || c.kind === 'repeat').map((c) => c.key) ??
			meta.columns.filter((c) => c.group === 'config').map((c) => c.key)
	);
	for (const key of [
		group.best_key ?? (await parent()).groups?.best_key,
		group.repeat_key,
		group.view.split,
		group.view.color
	])
		if (key) keys.add(key);
	await loadColumns(
		fetch,
		{ meta, page },
		meta.columns.flatMap((c, i) => (keys.has(c.key) ? [i] : [])),
		id
	);
	const chartUI =
		layout === 'charts' || page.layout === 'charts'
			? await import('#lib/components/chart-view.ts')
			: null;
	return { group, meta, runs: page, columns, primary, chartUI };
};
