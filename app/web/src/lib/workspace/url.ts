import { resolve } from '$app/paths';
import type { ResolvedPathname } from '$app/types';
import { orgSettingsHref, type OrgSection } from '#lib/settings.ts';
import type { RunQuery, SortOrder } from '#lib/types.ts';
import { readFilters, writeFilters } from './filters.ts';

// App URLs: an entity's projects, and workspaces with the run-page query they carry.

export const DEFAULT_SORT = 'created_at';
export const DEFAULT_ORDER: SortOrder = 'desc';
/** Runs per table page, unless the URL or the size last picked says another of `PAGE_SIZES`. */
export const PAGE_SIZE = 50;
/** The page sizes offered; Flock serves at most 500 runs per snapshot. */
export const PAGE_SIZES = [25, 50, 100, 250, 500] as const;

const isPageSize = (n: number) => (PAGE_SIZES as readonly number[]).includes(n);

/** Holds the page size last picked, on any project, so the server reads pages at it too. */
export const SIZE_COOKIE = 'flock_page_size';

/** The page size a `SIZE_COOKIE` holds: `PAGE_SIZE` unless it says another offered one. */
export const cookieSize = (value: string | undefined): number =>
	isPageSize(Number(value)) ? Number(value) : PAGE_SIZE;

/** The size last picked in this tab; until then the layout's, read from the cookie. */
let pickedSize: number | null = null;

/**
 * Runs per page when the URL doesn't say: the size picked last, on any project. In the browser
 * the cookie's size is kept from the first call on, so links leave out exactly that size.
 */
export function lastSize(fromCookie: number): number {
	if (pickedSize == null && typeof document !== 'undefined') pickedSize = fromCookie;
	return pickedSize ?? fromCookie;
}

/** Keep `size` for every project's pages, in this browser. */
export function rememberSize(size: number) {
	if (!isPageSize(size)) return;
	pickedSize = size;
	document.cookie = `${SIZE_COOKIE}=${size}; path=/; max-age=31536000; samesite=lax`;
}

/**
 * Run-page query from URL search params, at `size` runs per page unless they say another.
 * Only `page`, `sort`, `order`, `size`, `q` (the search) and `filters` affect data.
 */
export function readRunQuery(params: URLSearchParams, size = PAGE_SIZE): RunQuery {
	const page = Math.max(1, Math.floor(Number(params.get('page')) || 1));
	const sort = params.get('sort') || DEFAULT_SORT;
	const order: SortOrder = params.get('order') === 'asc' ? 'asc' : 'desc';
	const asked = Number(params.get('size'));
	if (isPageSize(asked)) size = asked;
	const search = params.get('q')?.trim() ?? '';
	return { page, sort, order, size, search, filters: readFilters(params.get('filters')) };
}

export function runQueryString(q: RunQuery): string {
	const params = new URLSearchParams({
		page: String(q.page),
		sort: q.sort,
		order: q.order,
		size: String(q.size)
	});
	if (q.search) params.set('q', q.search);
	const filters = writeFilters(q.filters);
	if (filters) params.set('filters', filters);
	return params.toString();
}

/** Search params for a workspace URL, omitting defaults so URLs stay short. */
export function applyRunQuery(params: URLSearchParams, q: RunQuery) {
	if (q.page === 1) params.delete('page');
	else params.set('page', String(q.page));
	if (q.sort === DEFAULT_SORT && q.order === DEFAULT_ORDER) {
		params.delete('sort');
		params.delete('order');
	} else {
		params.set('sort', q.sort);
		params.set('order', q.order);
	}
	// Short URLs at the size picked last; the size goes in once it's another (a link shared
	// opens at that one).
	if (q.size === lastSize(PAGE_SIZE)) params.delete('size');
	else params.set('size', String(q.size));
	if (q.search) params.set('q', q.search);
	else params.delete('q');
	const filters = writeFilters(q.filters);
	if (filters) params.set('filters', filters);
	else params.delete('filters');
}

/** Flock's sort syntax: `-column` for descending. The name column sorts by display name. */
export function flockSort(q: RunQuery): string {
	const key = q.sort === 'name' ? 'display_name' : q.sort;
	return q.order === 'desc' ? `-${key}` : key;
}

/** An entity's projects page. */
export const entityHref = (entity: string) => resolve('/(app)/[entity]', { entity });

/**
 * An organization's settings: one section's page, or without one their first (General for
 * admins, Members for everyone else).
 */
export const orgHref = (org: string, section?: OrgSection, anchor?: string) =>
	section
		? orgSettingsHref(org, section, anchor)
		: (resolve('/(app)/orgs/[org]', { org }) as ResolvedPathname);

/** Where a signed-out visitor signs in, coming back to the page they're on afterwards. */
export const loginHref = (url: { pathname: string; search: string }) =>
	`${resolve('/login')}?${new URLSearchParams({ next: url.pathname + url.search })}` as ResolvedPathname;

/** The current page with one search param set, or removed when null: tabs and filters. */
export function withParam(
	url: { pathname: string; search: string },
	key: string,
	value: string | null
): ResolvedPathname {
	return withParams(url, { [key]: value });
}

/** The current page with several search params set, each removed when null or undefined. */
export function withParams(
	url: { pathname: string; search: string },
	values: Record<string, string | null | undefined>
): ResolvedPathname {
	const search = new URLSearchParams(url.search);
	for (const [key, value] of Object.entries(values)) {
		if (value == null) search.delete(key);
		else search.set(key, value);
	}
	const qs = search.toString();
	return `${url.pathname}${qs ? `?${qs}` : ''}` as ResolvedPathname; // already base-relative
}

/** A project's workspace, without search params. */
export const projectHref = (entity: string, project: string) =>
	resolve('/(app)/[entity]/[project]', { entity, project });

/** A run's own page: its overview, charts, logs and files. */
export const runHref = (entity: string, project: string, run: string) =>
	resolve('/(app)/[entity]/[project]/runs/[run]', { entity, project, run });

/** URL of a workspace with the given search params; base-path aware. */
export function workspaceHref(
	entity: string,
	project: string,
	params: URLSearchParams
): ResolvedPathname {
	const search = params.toString();
	const route =
		`/(app)/[entity]/[project]${search ? `?${search}` : ''}` as `/(app)/[entity]/[project]?${string}`;
	return resolve(route, { entity, project });
}

/** The current workspace URL with some search params set (string) or removed (null). */
export function workspaceHrefWith(
	entity: string,
	project: string,
	search: string,
	changes: Record<string, string | null>
): ResolvedPathname {
	const params = new URLSearchParams(search);
	for (const [k, v] of Object.entries(changes)) {
		if (v == null) params.delete(k);
		else params.set(k, v);
	}
	return workspaceHref(entity, project, params);
}
