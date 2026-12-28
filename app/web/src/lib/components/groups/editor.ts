import {
	MAX_RUNS,
	classifyColumns,
	configOf,
	displayKey,
	finite,
	keysOf,
	loadCall,
	runsQueryApi,
	type RunRow,
	type RunsResult
} from '#lib/groups.ts';
import { t } from '#lib/i18n/index.ts';

type Fetch = typeof fetch;

/**
 * A request offered for the assistant: sent as `value`, in English whatever the reader's language,
 * and shown as `label`.
 */
export interface Prompt {
	value: string;
	label: string;
}

/** The run attributes the create and edit page show, beside the config. */
export const INFO_COLUMNS = ['display_name', 'state', 'created_at', 'group', 'tags', 'job_type'];

/**
 * What the create and edit page (D223) read: every run of the project (newest first, at most
 * `MAX_RUNS`) with its attributes and config, and the project's summary columns (a query of no
 * runs still names the columns a pattern matches). Summary values are read per column, for
 * the Best by column only (`runsQuery` with that column), as a project can log hundreds.
 */
export async function loadEditor(fetchFn: Fetch, entity: string, project: string) {
	const [runs, summary] = await Promise.all([
		loadCall<RunsResult>(fetchFn, runsQueryApi(entity, project), {
			method: 'POST',
			body: { columns: [...INFO_COLUMNS, 'config.*'], sort: ['-created_at'], limit: MAX_RUNS }
		}),
		loadCall<RunsResult>(fetchFn, runsQueryApi(entity, project), {
			method: 'POST',
			body: { columns: ['summary.*'], limit: 0 }
		}).catch(() => null)
	]);
	return { runs, summaryKeys: summary?.columns ?? [] };
}

/** What the assistant's empty thread offers when the project gives nothing better to say. */
export const fallbackPrompts = (): Prompt[] => [
	{ value: 'Only finished runs', label: t('groups.onlyFinished') },
	{ value: 'Only batch sizes up to 128', label: t('groups.onlyBatchSizes') },
	{ value: 'Leave out crashed runs', label: t('groups.leaveOutCrashed') }
];

/**
 * Three requests the assistant's empty thread offers (D224), from the project's own runs where
 * they say enough: a state the runs are in, a config number that varies and a middle value of
 * it, and a run to add by hand (`addable`, the runs not in the draft). Each falls back to its
 * `fallbackPrompts` entry.
 */
export function suggestPrompts(rows: readonly RunRow[], addable: readonly RunRow[]): Prompt[] {
	const states = new Map<string, number>();
	for (const r of rows) if (r.state) states.set(r.state, (states.get(r.state) ?? 0) + 1);
	const state = states.has('finished')
		? 'finished'
		: [...states].sort((a, b) => b[1] - a[1])[0]?.[0];

	let numeric: Prompt | null = null;
	for (const key of keysOf(classifyColumns(rows.map(configOf)), 'varies')) {
		const values = [...new Set(rows.map((r) => finite(r.cells[key])).filter((v) => v !== null))];
		if (values.length < 3) continue;
		values.sort((a, b) => a - b);
		const named = { key: displayKey(key), max: values[Math.floor((values.length - 1) / 2)] };
		numeric = {
			value: `Only ${named.key} up to ${named.max}`,
			label: t('groups.onlyUpTo', named)
		};
		break;
	}

	const run = addable.find((r) => r.name && r.name.length <= 40);
	const [finished, numbers, crashed] = fallbackPrompts();
	return [
		state && state !== 'finished'
			? { value: `Only ${state} runs`, label: t('groups.onlyState', { state }) }
			: finished,
		numeric ?? numbers,
		run
			? { value: `Add ${run.name} too`, label: t('groups.addRunToo', { run: run.name }) }
			: crashed
	];
}
