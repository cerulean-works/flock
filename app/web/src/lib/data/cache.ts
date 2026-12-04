import { browser } from '$app/env';
import { error } from '@sveltejs/kit';
import type { RunQuery, WorkspaceData, WorkspaceLayout } from '#lib/types.ts';
import { base64ToBytes } from '#lib/utils.ts';
import { runQueryString } from '#lib/workspace/url.ts';
import {
	forgetWorkspaceBytes,
	savedBytes,
	savedVersion,
	saveBytes,
	storageGeneration
} from './workspace-storage.ts';
import { decodeWorkspace } from './snapshot.ts';

/**
 * Client-side data cache.
 *
 * SvelteKit's own preloading keeps a single entry, which is not enough to keep neighbouring
 * pages and sort orders warm at the same time. Universal loads go through this cache instead:
 * on the server it is bypassed (every request renders fresh and SvelteKit inlines the response
 * into the HTML); in the browser the first call per URL hydrates from that inlined response,
 * and later calls — navigations, hover preloads, focus prefetches — share one in-flight promise.
 *
 * Pages are mutated in place by live updates while shown, and carry per-run history cursors,
 * so a cached page shown again catches up from where it left off (see #lib/data/live.ts).
 *
 * Encoding: the request made during SSR (and replayed once during hydration) asks for base64
 * text. SvelteKit inlines text verbatim and the browser decodes it natively in a couple of
 * milliseconds; inlining binary instead goes through a per-byte JS loop that costs hundreds of
 * milliseconds while the JIT is still cold. Every later request fetches raw binary.
 *
 * Each layout caches its projected cells separately. Visible chart panels populate their
 * page's series on demand and keep the sampled values when the viewer navigates back.
 */

type Fetch = typeof fetch;

const MAX_PAGES = 6;
const pages = new Map<string, Promise<WorkspaceData>>();
const inFlight = new Set<Promise<WorkspaceData>>();
export const curveNamespaces = new WeakMap<WorkspaceData['page'], string>();
let viewer: string | number | undefined;
let nextView:
	{ href: string; viewer: typeof viewer; workspace: Promise<WorkspaceData> } | undefined;

/** A tab switch within the live workspace can use its subscribed catalog in the route load. */
export function shareProjectView(href: string, workspace: Promise<WorkspaceData>) {
	const entry = { href: new URL(href, location.href).href, viewer, workspace };
	nextView = entry;
	return () => {
		if (nextView === entry) nextView = undefined;
	};
}

export function takeProjectView(url: URL, account: string | number) {
	if (nextView?.href !== url.href || nextView.viewer !== account) return;
	const { workspace } = nextView;
	nextView = undefined;
	return workspace;
}

export function forgetProject(entity: string, project: string) {
	clearRunPages();
	void forgetWorkspaceBytes(`${viewer}|${projectUrl(entity, project)}/`);
}

async function projectSnapshot(
	fetchFn: Fetch,
	url: string,
	key: string,
	q: RunQuery,
	inline: boolean
) {
	const started = storageGeneration();
	const tag = inline ? undefined : await savedVersion(key);
	let response = await fetchFn(
		inline ? url + '&enc=b64' : url,
		tag ? { headers: { 'if-none-match': tag } } : undefined
	);
	if (response.status === 304 && tag) {
		const bytes = await savedBytes(key, tag);
		if (bytes) {
			const data = decodeWorkspace(bytes, q);
			data.meta.now = Number(response.headers.get('x-workspace-now')) || Date.now() / 1000;
			return data;
		}
		response = await fetchFn(url);
	}
	if ([401, 403, 404].includes(response.status)) {
		clearRunPages();
		void forgetWorkspaceBytes(key.slice(0, key.lastIndexOf('/runs?') + 1));
	}
	await checked(response);
	const bytes = inline ? base64ToBytes(await response.text()).buffer : await response.arrayBuffer();
	const data = decodeWorkspace(bytes, q);
	const version = response.headers.get('etag');
	if (version) void saveBytes(key, version, bytes, started);
	return data;
}

async function checked(res: Response) {
	if (!res.ok) {
		const message = await res
			.json()
			.then((body: { message?: string }) => body.message)
			.catch(() => undefined);
		error(res.status as 400, message || res.statusText);
	}
	return res;
}

export const projectUrl = (entity: string, project: string) =>
	`/api/projects/${encodeURIComponent(entity)}/${encodeURIComponent(project)}`;

export const membersUrl = (org: string) => `/api/orgs/${encodeURIComponent(org)}/members`;

/** Who logged a project's runs, for viewers outside the org, who can't list its members. */
export const ownersUrl = (entity: string, project: string) =>
	`${projectUrl(entity, project)}/owners`;

/**
 * Where a page of runs is read: the project's, or with `group` set only that group's members
 * (026), which its page shows with the same table and charts.
 */
export function runPageUrl(
	entity: string,
	project: string,
	q: RunQuery,
	group?: number | null,
	layout?: WorkspaceLayout
) {
	const base = projectUrl(entity, project);
	const from = group == null ? `${base}/runs` : `${base}/groups/${group}/workspace`;
	return `${from}?${runQueryString(q)}${layout ? `&layout=${layout}` : ''}`;
}

/** The hydration replay must request exactly what SSR requested, so it is tracked explicitly. */
let hydrating = browser;

export function loadRunPage(
	fetchFn: Fetch,
	entity: string,
	project: string,
	q: RunQuery,
	group?: number | null,
	layout: WorkspaceLayout = 'table',
	account?: string | number,
	validate = false
): Promise<WorkspaceData> {
	const url = runPageUrl(entity, project, q, group, layout);
	const inline = !browser || hydrating;
	hydrating = false;
	if (browser && account !== undefined && viewer !== account) {
		clearRunPages();
		viewer = account;
	}
	const key = `${viewer}|${url}`;
	const run = () =>
		browser && group == null && viewer !== undefined
			? projectSnapshot(fetchFn, url, key, q, inline).then((data) => {
					curveNamespaces.set(data.page, key);
					return data;
				})
			: inline
				? fetchFn(`${url}&enc=b64`)
						.then(checked)
						.then((r) => r.text())
						.then((text) => decodeWorkspace(base64ToBytes(text).buffer, q))
				: fetchFn(url)
						.then(checked)
						.then((r) => r.arrayBuffer())
						.then((buf) => decodeWorkspace(buf, q));
	if (!browser) return run();

	let hit = pages.get(url);
	if (hit && (!validate || inFlight.has(hit))) {
		pages.delete(url); // refresh LRU position
	} else {
		const read = run();
		hit = read;
		inFlight.add(read);
		void read.then(
			() => inFlight.delete(read),
			() => {
				inFlight.delete(read);
				if (pages.get(url) === read) pages.delete(url);
			}
		);
	}
	pages.set(url, hit);
	while (pages.size > MAX_PAGES) pages.delete(pages.keys().next().value!);
	return hit;
}

export function isRunPageCached(
	entity: string,
	project: string,
	q: RunQuery,
	group?: number | null,
	layout: WorkspaceLayout = 'table'
) {
	return pages.has(runPageUrl(entity, project, q, group, layout));
}

/** Warm the cache for a page without navigating. Failures are ignored; navigation will retry. */
export function prefetchRunPage(
	entity: string,
	project: string,
	q: RunQuery,
	group?: number | null,
	layout: WorkspaceLayout = 'table'
) {
	if (!browser || isRunPageCached(entity, project, q, group, layout)) return;
	loadRunPage(fetch, entity, project, q, group, layout).catch(() => {});
}

/** Forget every cached page, e.g. when new runs shift page boundaries. */
export function clearRunPages() {
	pages.clear();
	nextView = undefined;
}
