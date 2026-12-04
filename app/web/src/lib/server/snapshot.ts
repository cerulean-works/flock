import { createHash } from 'node:crypto';
import type { Cookies } from '@sveltejs/kit';
import { cookieView, VIEW_COOKIE } from '#lib/workspace/project-view.svelte.ts';
import { flockFilter } from '#lib/workspace/filters.ts';
import { cookieSize, flockSort, readRunQuery, SIZE_COOKIE } from '#lib/workspace/url.ts';
import { flock } from './flock.ts';

// Read independently of the sidebar so the workspace request can start alongside its data.
export function workspacePreferences({ cookies }: { cookies: Cookies }) {
	return {
		pageSize: cookieSize(cookies.get(SIZE_COOKIE)),
		projectView: cookieView(cookies.get(VIEW_COOKIE))
	};
}

/**
 * One page of runs as Flock's binary workspace snapshot (`path`: a project's `/workspace`, or a
 * group's), searched, filtered, sorted and paged as the page's URL asks. `enc=b64` returns it as
 * base64 text; that variant is only requested during SSR, where SvelteKit inlines the response
 * into the HTML (see #lib/data/cache.ts). `inline=N` leaves out the curves of runs past the
 * first N that aren't running, which the page reads afterwards (D238).
 */
export async function relaySnapshot(
	path: string,
	url: URL,
	validator?: string | null
): Promise<Response> {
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
	const layout = url.searchParams.get('layout');
	if (layout) search.set('layout', layout);
	const inline = url.searchParams.get('inline');
	if (inline && /^\d+$/.test(inline)) search.set('inline', inline);
	const response = await flock(`${path}?${search}`);
	if (!layout || validator === undefined) return relayBinary(response, url);
	// The read above enforces project access on every validation. Exclude only the render
	// clock and alignment padding; edits to projected cells or catalog metadata change the tag.
	const bytes = Buffer.from(await response.arrayBuffer());
	const end = 8 + bytes.readUInt32LE(4);
	const header = JSON.parse(bytes.toString('utf8', 8, end));
	const now = header.now;
	delete header.now;
	const tag =
		'W/"' +
		createHash('sha256')
			.update(JSON.stringify(header))
			.update(bytes.subarray(Math.ceil(end / 8) * 8))
			.digest('base64url') +
		'"';
	const headers = { etag: tag, 'cache-control': 'no-store', 'x-workspace-now': String(now) };
	if (validator === tag) return new Response(null, { status: 304, headers });
	const base64 = url.searchParams.get('enc') === 'b64';
	return new Response(base64 ? bytes.toString('base64') : bytes, {
		headers: { ...headers, 'content-type': base64 ? 'text/plain' : 'application/octet-stream' }
	});
}

/**
 * Some runs' curves: the pending runs' logged metrics (D239), or with `system=true&history=false`
 * the page's system metrics (D241).
 */
export async function relayCurves(path: string, url: URL): Promise<Response> {
	const params = url.searchParams;
	const search = new URLSearchParams({ runs: params.get('runs') ?? '' });
	for (const metric of params.getAll('keys')) search.append('keys', metric);
	for (const key of ['points', 'system_points', 'system', 'history', 'x_min', 'x_max']) {
		const value = params.get(key);
		if (value) search.set(key, value);
	}
	return relayBinary(await flock(`${path}/curves?${search}`), url);
}

/** Embed a binary response in page HTML without serializing its bytes as JS numbers. */
export async function snapshotBase64(res: Response): Promise<string> {
	return Buffer.from(await res.arrayBuffer()).toString('base64');
}

async function relayBinary(res: Response, url: URL): Promise<Response> {
	const headers = { 'cache-control': 'no-store' };
	if (url.searchParams.get('enc') === 'b64') {
		const body = await snapshotBase64(res);
		return new Response(body, { headers: { ...headers, 'content-type': 'text/plain' } });
	}
	return new Response(res.body, {
		headers: { ...headers, 'content-type': 'application/octet-stream' }
	});
}
