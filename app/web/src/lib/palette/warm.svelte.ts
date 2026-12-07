/**
 * The org's lists the palette searches, kept for the session: read at idle once the app is up,
 * so the first ⌘K can already search them, and again on opening once they're old. (Places
 * opened in the palette are kept by its controller.)
 */
import { datasetCall, datasetsApi } from '#lib/datasets.ts';
import { folderApi } from '#lib/models.ts';
import type { Bucket, DatasetAt, DatasetFolder, ModelAt, ModelFolder } from '#lib/types.ts';

/** Read again when older than this, on the next ⌘K. */
const STALE_MS = 5 * 60_000;

export interface OrgData {
	org: string;
	/** The top dataset and model folders, and the live buckets. */
	tops: { datasets: string[]; models: string[]; buckets: string[] } | null;
	/** Every dataset and model in the first folders walked (Flock has no search across them). */
	deep: {
		datasets: { name: string; path: string; version: number | null }[];
		models: { name: string; primary: number | null }[];
	} | null;
	at: number;
}

export const orgData = $state<{ current: OrgData | null }>({ current: null });
let reading: string | null = null;

/** Reads the org's lists unless they were read lately (or are being read). */
export function warm(org: string) {
	const now = orgData.current;
	if (reading === org || (now?.org === org && Date.now() - now.at < STALE_MS)) return;
	reading = org;
	void read(org).finally(() => {
		if (reading === org) reading = null;
	});
}

async function read(o: string) {
	// The tops first: few reads, shown as soon as they're in.
	const [datasets, models, buckets] = await Promise.all([
		datasetCall<DatasetFolder | DatasetAt>(datasetsApi(o, 'at', { path: '' }))
			.then((at) => (at.kind === 'folder' ? at.folders.map((f) => f.path) : []))
			.catch(() => [] as string[]),
		datasetCall<ModelFolder | ModelAt>(folderApi(o, ''))
			.then((at) => (at.kind === 'folder' ? at.folders.map((f) => f.path) : []))
			.catch(() => [] as string[]),
		fetch(`/api/storage/${encodeURIComponent(o)}`)
			.then(async (res) => {
				if (!res.ok) throw new Error(`Flock answered ${res.status}`);
				const { buckets } = (await res.json()) as { buckets: Bucket[] };
				return buckets
					.filter((x) => x.deleted_at === undefined || x.deleted_at === null)
					.map((x) => x.name);
			})
			.catch(() => [] as string[])
	]);
	const kept = orgData.current?.org === o ? orgData.current.deep : null;
	orgData.current = { org: o, tops: { datasets, models, buckets }, deep: kept, at: Date.now() };

	// Then the walk: the first 60 folders of each, two reads at a time (four in all).
	const deep: NonNullable<OrgData['deep']> = { datasets: [], models: [] };
	async function walk(read: (path: string) => Promise<string[]>) {
		const queue = [''];
		let budget = 60;
		const worker = async () => {
			while (queue.length && budget > 0) {
				budget--;
				queue.push(...(await read(queue.shift()!).catch(() => [])));
			}
		};
		await Promise.all([worker(), worker()]);
	}
	await Promise.all([
		walk(async (path) => {
			const at = await datasetCall<DatasetFolder | DatasetAt>(datasetsApi(o, 'at', { path }));
			if (at.kind !== 'folder') return [];
			for (const d of at.datasets) deep.datasets.push(d);
			return at.folders.map((f) => f.path);
		}),
		walk(async (path) => {
			const at = await datasetCall<ModelFolder | ModelAt>(folderApi(o, path));
			if (at.kind !== 'folder') return [];
			for (const m of at.models) deep.models.push(m);
			return at.folders.map((f) => f.path);
		})
	]);
	if (orgData.current?.org === o) orgData.current = { ...orgData.current, deep };
}
