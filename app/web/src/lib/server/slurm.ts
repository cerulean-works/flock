import type { ClusterGlance } from '#lib/home/cluster.ts';
import { canopyConfigured, canopyGet, canopyPage } from '#lib/server/canopy.ts';

interface Utilization {
	series: {
		capacity: number | null;
		current: number | null;
		points: { t: string; allocated: number | null }[];
	}[];
}

/** Home must not wait on another service: past this, the tile says Canopy didn't answer. */
const TIMEOUT_MS = 1500;

/**
 * A glance this fresh is served as is: Home's 30 s poll reloads its whole load, and every open
 * Home would otherwise ask Canopy again each time.
 */
const FRESH_MS = 60_000;

/** The last glance Canopy gave and the read in flight, shared by every request. */
let last: { at: number; value: ClusterGlance } | null = null;
let inflight: Promise<ClusterGlance | null> | null = null;

/**
 * A glance at Canopy's Slurm caches (its read-only `/api/slurm`; nothing runs on the clusters for
 * this), read at most once a minute. Null when Canopy isn't configured, or doesn't answer in time.
 */
export async function clusterGlance(): Promise<ClusterGlance | null> {
	if (!canopyConfigured()) return null;
	if (last && Date.now() - last.at < FRESH_MS) return last.value;
	inflight ??= readGlance().then((value) => {
		// A failed read isn't kept: the next poll asks again.
		if (value) last = { at: Date.now(), value };
		inflight = null;
		return value;
	});
	return inflight;
}

async function readGlance(): Promise<ClusterGlance | null> {
	const get = async <T>(path: string) => {
		const res = await canopyGet(path, TIMEOUT_MS);
		if (!res.ok) throw new Error(`canopy answered ${res.status}`);
		return (await res.json()) as T;
	};
	try {
		const [use, jobs] = await Promise.all([
			get<Utilization>('/api/slurm/utilization?cluster=all'),
			get<{ data: { jobs: { state: string }[] } }>('/api/slurm/jobs?cluster=all')
		]);
		// The classes summed, bucket by bucket (they share Canopy's buckets).
		const byTime = new Map<string, number | null>();
		for (const s of use.series)
			for (const p of s.points) {
				const was = byTime.get(p.t);
				byTime.set(p.t, p.allocated == null ? (was ?? null) : (was ?? 0) + p.allocated);
			}
		// Classes with no capacity configured count only while none of their GPUs are held:
		// an idle unconfigured class (no GB200 jobs yet) shouldn't hide the bar.
		const counted = use.series.filter((s) => s.capacity != null || (s.current ?? 0) > 0);
		const capacities = counted.map((s) => s.capacity);
		let running = 0;
		let pending = 0;
		for (const j of jobs.data.jobs) {
			if (j.state === 'RUNNING') running++;
			else if (j.state === 'PENDING') pending++;
		}
		return {
			href: canopyPage('/slurm'),
			allocated: use.series.reduce((n, s) => n + (s.current ?? 0), 0),
			capacity:
				capacities.length && capacities.every((c) => c != null)
					? capacities.reduce<number>((n, c) => n + c!, 0)
					: null,
			points: [...byTime]
				.map(([t, y]) => ({ x: Date.parse(t) / 1000, y }))
				.sort((a, b) => a.x - b.x),
			running,
			pending
		};
	} catch {
		return null;
	}
}
