import { projectUrl } from '#lib/data/cache.ts';
import { decodeRunCurves } from '#lib/data/run.ts';

/** A run's curve as the history read sends it; sampled ones carry envelopes (D248). */
export interface Curve {
	x: ArrayLike<number>;
	y: Float32Array | (number | null)[];
	lo?: ArrayLike<number | null>;
	hi?: ArrayLike<number | null>;
}

/** Points a tile draws: enough for its shape, little to send. */
const POINTS = 160;

/**
 * A run's curves for Home's tiles: `keys` only, or every metric (to find its loss). Read again
 * on every call: live runs grow, and Home re-reads them on its poll.
 */
export async function runCurves(
	org: string,
	project: string,
	run: string,
	keys?: string[],
	signal?: AbortSignal
): Promise<Record<string, Curve>> {
	const search = new URLSearchParams({ max_points: String(POINTS), mappings: 'false' });
	for (const key of keys ?? []) search.append('keys', key);
	const res = await fetch(
		`${projectUrl(org, project)}/runs/${encodeURIComponent(run)}/curves?${search}`,
		{ signal }
	);
	if (!res.ok) throw new Error(`Flock answered ${res.status}`);
	const { series } = decodeRunCurves(await res.arrayBuffer());
	return Object.fromEntries(
		Array.from(series, ([key, s]) => [key, { x: s.x, y: s.y, ...s.envelope }])
	);
}

/** The last finite value, and the change over the last stretch of the curve (a fifth of it). */
export function reading(c: Curve): { last: number | null; delta: number | null } {
	const ys = c.y.filter((v): v is number => v != null && Number.isFinite(v));
	if (!ys.length) return { last: null, delta: null };
	const last = ys[ys.length - 1];
	const back = ys[Math.max(0, Math.floor(ys.length * 0.8) - 1)];
	return { last, delta: ys.length > 4 ? last - back : null };
}

/**
 * The points a spark draws, `[x, y, low, high]` for each finite value: `low` and `high` span
 * the rows the point stands for when the curve was sampled (D248), so a spike between sampled
 * points still shows; otherwise both are the value.
 */
export function sparkPoints(c: Curve): [number, number, number, number][] {
	const out: [number, number, number, number][] = [];
	for (let i = 0; i < c.x.length; i++) {
		const y = c.y[i];
		if (y == null || !Number.isFinite(y)) continue;
		const lo = c.lo?.[i];
		const hi = c.hi?.[i];
		out.push([
			c.x[i],
			y,
			lo != null && Number.isFinite(lo) ? Math.min(lo, y) : y,
			hi != null && Number.isFinite(hi) ? Math.max(hi, y) : y
		]);
	}
	return out;
}
