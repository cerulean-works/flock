import { flockFilter } from '#lib/workspace/filters.ts';
import { flockSort, readRunQuery } from '#lib/workspace/url.ts';
import { flock } from './flock.ts';

/**
 * One page of runs as Flock's binary workspace snapshot (`path`: a project's `/workspace`, or a
 * group's), searched, filtered, sorted and paged as the page's URL asks. `enc=b64` returns it as
 * base64 text; that variant is only requested during SSR, where SvelteKit inlines the response
 * into the HTML (see #lib/data/cache.ts). `inline=N` leaves out the curves of runs past the
 * first N that aren't running, which the page reads afterwards (D238).
 */
export async function relaySnapshot(path: string, url: URL): Promise<Response> {
	const q = readRunQuery(url.searchParams);
	const search = new URLSearchParams({
		sort: flockSort(q),
		offset: String((q.page - 1) * q.size),
		limit: String(q.size),
		system: 'true',
		// System metrics are named, their curves read once the page is shown (D241).
		system_curves: 'false'
	});
	const filter = flockFilter(q.search, q.filters);
	if (filter) search.set('filter', JSON.stringify(filter));
	const inline = url.searchParams.get('inline');
	if (inline && /^\d+$/.test(inline)) search.set('inline', inline);
	return relayBinary(await flock(`${path}?${search}`), url);
}

/**
 * Some runs' curves: the pending runs' logged metrics (D239), with `system=true&history=false`
 * the page's system metrics (D241), or some metrics' (`keys`) in more detail: within a zoom's
 * range (`x_min`, `x_max`) or at every point (`points=0`, D249).
 */
export async function relayCurves(path: string, url: URL): Promise<Response> {
	const params = url.searchParams;
	const search = new URLSearchParams({ runs: params.get('runs') ?? '' });
	for (const key of ['points', 'system', 'history', 'system_points', 'keys', 'x_min', 'x_max']) {
		const value = params.get(key);
		if (value) search.set(key, value);
	}
	return relayBinary(await flock(`${path}/curves?${search}`), url);
}

async function relayBinary(res: Response, url: URL): Promise<Response> {
	const headers = { 'cache-control': 'no-store' };
	if (url.searchParams.get('enc') === 'b64') {
		const body = Buffer.from(await res.arrayBuffer()).toString('base64');
		return new Response(body, { headers: { ...headers, 'content-type': 'text/plain' } });
	}
	return new Response(res.body, {
		headers: { ...headers, 'content-type': 'application/octet-stream' }
	});
}
