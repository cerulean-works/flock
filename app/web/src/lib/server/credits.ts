import { FLOCK_CANOPY_BURN_PROJECT, FLOCK_CANOPY_BURN_TOKEN } from '$app/env/private';

import type { Credits } from '#lib/home/credits.ts';
import { canopyConfigured, canopyGet, canopyPage } from '#lib/server/canopy.ts';

/**
 * Canopy's first answer after a while can be slow (a cold connection, its Burn snapshot warming
 * up): Home streams the tile in rather than wait, so this can be generous. Past it, the tile says
 * Canopy didn't answer.
 */
const TIMEOUT_MS = 10_000;
/** A summary this fresh is served as is; the wallet moves slowly. */
const FRESH_MS = 60_000;
/** When Canopy doesn't answer, a summary this old still stands in for it. */
const STALE_MS = 6 * 3_600_000;

/** The last good summary per query, and the fetch in flight, shared by every request. */
const cache = new Map<string, { at: number; value: Credits }>();
const inflight = new Map<string, Promise<Credits | null>>();

/**
 * The NCHC wallet and one month's spend (this month by default), from Canopy's Burn snapshot.
 * Null when Canopy isn't configured, or doesn't answer and nothing recent is cached.
 */
export async function creditsSummary(
	month?: string | null,
	/** How long this caller waits; the fetch itself runs on, to fill the cache for the next. */
	waitMs = 1500
): Promise<Credits | null> {
	if (!canopyConfigured()) return null;
	const params = new URLSearchParams();
	if (FLOCK_CANOPY_BURN_PROJECT) params.set('project', FLOCK_CANOPY_BURN_PROJECT);
	if (month && /^\d{4}-\d{2}$/.test(month)) params.set('month', month);
	const key = params.toString();
	const hit = cache.get(key);
	if (hit && Date.now() - hit.at < FRESH_MS) return hit.value;
	let pending = inflight.get(key);
	if (!pending) {
		pending = fetchSummary(params)
			.then((value) => {
				if (value) cache.set(key, { at: Date.now(), value });
				return value;
			})
			.finally(() => inflight.delete(key));
		inflight.set(key, pending);
	}
	const value = await Promise.race([
		pending,
		new Promise<null>((done) => setTimeout(() => done(null), waitMs))
	]);
	if (value) return value;
	return hit && Date.now() - hit.at < STALE_MS ? hit.value : null;
}

async function fetchSummary(params: URLSearchParams): Promise<Credits | null> {
	try {
		const res = await canopyGet(
			`/api/burn/summary${params.size ? `?${params}` : ''}`,
			TIMEOUT_MS,
			FLOCK_CANOPY_BURN_TOKEN ? { Authorization: `Bearer ${FLOCK_CANOPY_BURN_TOKEN}` } : {}
		);
		if (!res.ok) return null;
		const summary = (await res.json()) as Credits;
		// Only the fields Flock shows reach the browser: Canopy's summary also carries each
		// member's spend. Its own `url` is built from the address it was asked at, an internal one
		// when Flock reaches it on Dokploy's network, so the link is Canopy's public Burn page.
		const { project, generated_at, balance, granted, valid_to, month, runway } = summary;
		return {
			project,
			generated_at,
			balance,
			granted,
			valid_to,
			month: { month: month.month, spent: month.spent, by_service: month.by_service },
			runway,
			url: canopyPage(`/burn?project=${encodeURIComponent(project.id)}`)
		};
	} catch {
		return null;
	}
}
