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
		system: 'true'
	});
	const filter = flockFilter(q.search, q.filters);
	if (filter) search.set('filter', JSON.stringify(filter));
	const inline = url.searchParams.get('inline');
	if (inline && /^\d+$/.test(inline)) search.set('inline', inline);
	return relayBinary(await flock(`${path}?${search}`), url);
}

/** Some runs' curves (D239): the pending runs of a snapshot read with `inline`. */
export async function relayCurves(path: string, url: URL): Promise<Response> {
	const search = new URLSearchParams({
		runs: url.searchParams.get('runs') ?? '',
		points: url.searchParams.get('points') ?? '',
		system: 'true'
	});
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
