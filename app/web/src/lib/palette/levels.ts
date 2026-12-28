/**
 * The places that open inside the palette and read Flock: a project (its groups and runs), a
 * run (its tabs), a folder of datasets or models, a dataset or model (its tabs and versions),
 * a bucket. Each only reads, so the palette may read it ahead as the cursor rests on its row.
 */
import type { CommandItem, Level } from '@cerulean-works/ui';
import { datasetCall, datasetsApi, datasetsHref } from '#lib/datasets.ts';
import { compareHref } from '#lib/evals.ts';
import { groupHref, type GroupList } from '#lib/groups.ts';
import { t } from '#lib/i18n/index.ts';
import { folderApi, modelApi, modelCall, modelsHref } from '#lib/models.ts';
import { bucketApi, nameOf, objectHref } from '#lib/storage.ts';
import type {
	Bucket,
	DatasetAt,
	DatasetFolder,
	Listing,
	ModelAt,
	ModelFolder,
	ModelVersionsPage,
	VersionsPage
} from '#lib/types.ts';
import { flockFilter } from '#lib/workspace/filters.ts';
import { runHref } from '#lib/workspace/url.ts';

export async function getJson<T>(
	url: string,
	signal?: AbortSignal,
	init: RequestInit = {}
): Promise<T> {
	const res = await fetch(url, { ...init, signal });
	if (!res.ok) throw new Error(`Flock answered ${res.status}`);
	return (await res.json()) as T;
}

const projectApi = (o: string, project: string) =>
	`/api/projects/${encodeURIComponent(o)}/${encodeURIComponent(project)}`;

const STATE_TOKENS: Record<string, string> = {
	running: 'running',
	preempting: 'preempting',
	finished: 'finished',
	crashed: 'failed',
	failed: 'failed'
};

/** A run state's colour, for the swatch that takes a run row's icon's place. */
export const stateColor = (state: string) => `var(--state-${STATE_TOKENS[state] ?? 'idle'})`;

/** A page of an item at one of its tabs. */
const tabHref = (href: string, tab: string) => `${href}?tab=${tab}`;

/**
 * A project: its groups, then its latest runs (Flock searches them as you type). The groups are
 * read once when the level opens and matched here; only the runs are read again per query.
 */
export function projectLevel(o: string, name: string): Level {
	const base = projectApi(o, name);
	let groupList: Promise<GroupList | null> | undefined;
	return {
		id: `project:${o}/${name}`,
		label: name,
		searched: true,
		async load(query, signal) {
			groupList ??= getJson<GroupList>(`${base}/groups`).catch(() => null);
			const [list, runs] = await Promise.all([
				groupList,
				getJson<{ ids: string[]; data: Record<string, unknown[]> }>(`${base}/runs/query`, signal, {
					method: 'POST',
					headers: { 'content-type': 'application/json' },
					body: JSON.stringify({
						filter: flockFilter(query, []),
						sort: ['-created_at'],
						limit: 50,
						columns: ['display_name', 'job_type', 'state']
					})
				})
			]);
			// Flock searches the runs; the groups are matched here, by name.
			const groups = (list?.groups ?? []).filter((g) =>
				g.name.toLowerCase().includes(query.trim().toLowerCase())
			);
			return [
				...groups.map((g): CommandItem => ({
					id: String(g.id),
					label: g.name,
					group: t('common.groups'),
					href: groupHref(o, name, g.id),
					color: g.color
				})),
				...runs.ids.map((id, i): CommandItem => {
					const label = String(runs.data.display_name?.[i] ?? id);
					const job = (runs.data.job_type?.[i] ?? null) as string | null;
					const state = runs.data.state?.[i] as string | undefined;
					return {
						...runItem(o, name, id, label, job),
						color: state ? stateColor(state) : undefined
					};
				})
			];
		}
	};
}

/**
 * A run: its tabs and Compare with…. An eval run's open on Results; a run listed without its
 * job type (the page's runs) is asked for it when opened.
 */
export const runLevel = (
	o: string,
	project: string,
	id: string,
	label: string,
	job?: string | null
): Level => ({
	id: `run:${o}/${project}/${id}`,
	label,
	async load(_, signal) {
		let kind = job;
		if (kind === undefined) {
			const one = await getJson<{ data: Record<string, unknown[]> }>(
				`${projectApi(o, project)}/runs/query`,
				signal,
				{
					method: 'POST',
					headers: { 'content-type': 'application/json' },
					body: JSON.stringify({ filter: { name: id }, limit: 1, columns: ['job_type'] })
				}
			).catch(() => null);
			kind = (one?.data.job_type?.[0] ?? null) as string | null;
		}
		const href = runHref(o, project, id);
		const pages: Omit<CommandItem, 'group'>[] = [
			...(kind === 'eval'
				? [
						{
							id: 'results',
							label: t('palette.results'),
							keywords: ['results'],
							href,
							icon: 'list-checks' as const
						}
					]
				: []),
			{
				id: 'charts',
				label: t('common.charts'),
				keywords: ['charts'],
				href: tabHref(href, 'charts'),
				icon: 'chart-line'
			},
			{
				id: 'logs',
				label: t('palette.logs'),
				keywords: ['logs'],
				href: tabHref(href, 'logs'),
				icon: 'scroll-text'
			},
			{
				id: 'files',
				label: t('common.files'),
				keywords: ['files'],
				href: tabHref(href, 'files'),
				icon: 'file'
			},
			{
				id: 'compare',
				label: t('palette.compareWith'),
				keywords: ['compare', 'with'],
				href: compareHref(o, project, id),
				icon: 'columns-2'
			}
		];
		return pages.map((page) => ({ ...page, group: t('palette.pages') }));
	}
});

/** A run's row under Runs: Enter goes to it, Tab opens its tabs. */
export const runItem = (
	o: string,
	project: string,
	id: string,
	label: string,
	job?: string | null,
	detail?: string
): CommandItem => ({
	id: `${project}/${id}`,
	label,
	group: t('common.runs'),
	keywords: detail ? [id, detail] : [id],
	href: runHref(o, project, id),
	detail,
	icon: 'activity',
	level: () => runLevel(o, project, id, label, job)
});

/** A folder of the org's datasets (`path` empty for the top). */
export const datasetLevel = (o: string, path: string): Level => ({
	id: `datasets:${o}/${path}`,
	label: nameOf(path),
	async load(_, signal) {
		const at = await datasetCall<DatasetFolder | DatasetAt>(datasetsApi(o, 'at', { path }), {
			signal
		});
		if (at.kind !== 'folder') return [];
		return [
			...at.folders.map((f) => datasetFolder(o, f.path, t('palette.folders'))),
			...at.datasets.map((d) => datasetItem(o, d.path, d.name, d.version))
		];
	}
});

export const datasetFolder = (o: string, path: string, group: string): CommandItem => ({
	id: path,
	label: nameOf(path),
	group,
	keywords: [path],
	href: datasetsHref(o, path),
	icon: 'folder',
	level: () => datasetLevel(o, path)
});

export const datasetItem = (
	o: string,
	path: string,
	name: string,
	primary: number | null
): CommandItem => ({
	id: path,
	label: name,
	group: t('common.datasets'),
	keywords: [path],
	href: datasetsHref(o, path),
	icon: 'database',
	level: () => datasetItemLevel(o, path, primary)
});

/** A folder of the org's models (`path` empty for the top). */
export const modelLevel = (o: string, path: string): Level => ({
	id: `models:${o}/${path}`,
	label: nameOf(path),
	async load(_, signal) {
		const at = await datasetCall<ModelFolder | ModelAt>(folderApi(o, path), { signal });
		if (at.kind !== 'folder') return [];
		return [
			...at.folders.map((f) => modelFolder(o, f.path, t('palette.folders'))),
			...at.models.map((m) => modelItem(o, m.name, m.primary))
		];
	}
});

export const modelFolder = (o: string, path: string, group: string): CommandItem => ({
	id: path,
	label: nameOf(path),
	group,
	keywords: [path],
	href: modelsHref(o, path),
	icon: 'folder',
	level: () => modelLevel(o, path)
});

export const modelItem = (o: string, name: string, primary: number | null): CommandItem => ({
	id: name,
	label: nameOf(name),
	group: t('common.models'),
	keywords: [name],
	href: modelsHref(o, name),
	icon: 'box',
	level: () => modelItemLevel(o, name, primary)
});

/** The versions of a dataset or model, the primary one marked, each a way to its page. */
const versionItems = (
	href: string,
	versions: { number: number; tags: string[] }[],
	primary: number | null
): CommandItem[] =>
	versions.map((v) => ({
		id: String(v.number),
		label: `v${v.number}`,
		group: t('common.versions'),
		keywords: v.tags,
		detail: v.number === primary ? t('palette.primary') : v.tags.join(', ') || undefined,
		href: `${href}?version=${v.number}`,
		icon: 'git-commit-horizontal'
	}));

/** A dataset: its tabs, then its versions (the newest page of them). */
const datasetItemLevel = (o: string, path: string, primary: number | null): Level => ({
	id: `dataset:${o}/${path}`,
	label: nameOf(path),
	async load(_, signal) {
		const href = datasetsHref(o, path);
		const list = await datasetCall<VersionsPage>(datasetsApi(o, 'versions', { path }), {
			signal
		}).catch(() => null);
		const pages: CommandItem[] = [
			{
				id: 'about',
				label: t('palette.about'),
				keywords: ['about'],
				group: t('palette.pages'),
				href,
				icon: 'info'
			},
			{
				id: 'rows',
				label: t('palette.viewer'),
				keywords: ['viewer'],
				group: t('palette.pages'),
				href: tabHref(href, 'rows'),
				icon: 'table'
			},
			{
				id: 'schema',
				label: t('palette.schema'),
				keywords: ['schema'],
				group: t('palette.pages'),
				href: tabHref(href, 'schema'),
				icon: 'list-tree'
			},
			{
				id: 'versions',
				label: t('common.versions'),
				keywords: ['versions'],
				group: t('palette.pages'),
				href: tabHref(href, 'versions'),
				icon: 'git-commit-horizontal'
			}
		];
		const versions = (list?.versions ?? []).map((v) => ({ number: v.version, tags: v.tags }));
		return [...pages, ...versionItems(href, versions, primary)];
	}
});

/** A model: its tabs, then its versions (the newest page of them). */
const modelItemLevel = (o: string, name: string, primary: number | null): Level => ({
	id: `model:${o}/${name}`,
	label: nameOf(name),
	async load(_, signal) {
		const href = modelsHref(o, name);
		const list = await modelCall<ModelVersionsPage>(modelApi(o, name, 'versions'), {
			signal
		}).catch(() => null);
		const pages: CommandItem[] = [
			{
				id: 'overview',
				label: t('palette.overview'),
				keywords: ['overview'],
				group: t('palette.pages'),
				href,
				icon: 'file-text'
			},
			{
				id: 'versions',
				label: t('common.versions'),
				keywords: ['versions'],
				group: t('palette.pages'),
				href: tabHref(href, 'versions'),
				icon: 'git-commit-horizontal'
			},
			{
				id: 'evals',
				label: t('common.evals'),
				keywords: ['evals'],
				group: t('palette.pages'),
				href: tabHref(href, 'evals'),
				icon: 'list-checks'
			},
			{
				id: 'files',
				label: t('common.files'),
				keywords: ['files'],
				group: t('palette.pages'),
				href: tabHref(href, 'files'),
				icon: 'file'
			}
		];
		return [...pages, ...versionItems(href, list?.versions ?? [], primary)];
	}
});

/** A folder of a bucket (`prefix` empty for its top, else ending in `/`). */
const bucketLevel = (o: string, bucket: string, prefix: string): Level => ({
	id: `bucket:${o}/${bucket}/${prefix}`,
	label: prefix ? nameOf(prefix) : bucket,
	async load(_, signal) {
		const at = await getJson<Listing>(
			`${bucketApi(o, bucket, 'objects')}?${new URLSearchParams({ prefix })}`,
			signal
		);
		return [
			...at.folders.map((key): CommandItem => ({
				id: key,
				label: nameOf(key),
				group: t('palette.folders'),
				keywords: [key],
				href: objectHref(o, bucket, key),
				icon: 'folder',
				level: () => bucketLevel(o, bucket, key)
			})),
			...at.objects.map((obj): CommandItem => ({
				id: obj.key,
				label: nameOf(obj.key),
				group: t('common.files'),
				keywords: [obj.key],
				href: objectHref(o, bucket, obj.key),
				icon: 'file'
			}))
		];
	}
});

export const bucketItem = (o: string, name: string): CommandItem => ({
	id: name,
	label: name,
	group: t('palette.buckets'),
	href: objectHref(o, name),
	icon: 'hard-drive',
	level: () => bucketLevel(o, name, '')
});

/** The org's buckets. */
export const storageLevel = (o: string): Level => ({
	id: `storage:${o}`,
	label: t('common.storage'),
	async load(_, signal) {
		const b = await getJson<{ buckets: Bucket[] }>(`/api/storage/${encodeURIComponent(o)}`, signal);
		return b.buckets
			.filter((x) => x.deleted_at === undefined || x.deleted_at === null)
			.map((x) => bucketItem(o, x.name));
	}
});
