import { CHOICES, homeFirst, type ScoredChoice } from '#lib/run-choices.ts';
import type { RunChoice } from '#lib/types.ts';

/**
 * The org's runs matching `q`, ranked by Flock's org-wide search (`GET /orgs/{org}/runs/search`,
 * D257), the home project's first among equals. Nothing when Flock refuses.
 */
export async function orgChoices(
	flock: (path: string) => Promise<Response>,
	org: string,
	q: string,
	home: { entity: string; project: string } | null = null
): Promise<RunChoice[]> {
	const query = new URLSearchParams({ q, limit: String(CHOICES) });
	const res = await flock(`/api/v1/orgs/${encodeURIComponent(org)}/runs/search?${query}`).catch(
		() => null
	);
	if (!res?.ok) return [];
	const { runs } = (await res.json()) as { runs: ScoredChoice[] };
	return homeFirst(runs, home);
}
