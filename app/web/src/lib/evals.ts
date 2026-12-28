import { t, type MessageKey } from '#lib/i18n/index.ts';
import { evalsCompareHref } from '#lib/leaderboard.ts';
import { formatNumber } from './utils.ts';
import type {
	EvalResults,
	EvalRow,
	EvalScores,
	ItemKeep,
	ItemsView,
	ModelEvalRun
} from './types.ts';
import { withParams } from './workspace/url.ts';

/**
 * The schemas of eval's results file the dashboard reads (025 D184): eval's own reader's
 * `READ_SCHEMAS`, which `tests/app/test_evals.py` holds this list to.
 */
export const RESULT_SCHEMAS = [8, 9, 10, 11, 12, 13];

/**
 * Whether a run file is a results file the dashboard can show (025 D184). It is the run's own
 * upload, so it's checked before any page trusts its shape: schemas 8 to 10 need every field
 * the pages read, with task and suite names each used once. Another schema only needs its
 * number, for the note that says it isn't read.
 */
export function isEvalResults(value: unknown): value is EvalResults {
	const object = (v: unknown): v is Record<string, unknown> =>
		typeof v === 'object' && v !== null && !Array.isArray(v);
	if (!object(value) || typeof value.schema_version !== 'number') return false;
	if (!RESULT_SCHEMAS.includes(value.schema_version)) return true;
	const { provenance, tasks, suites } = value;
	if (!object(provenance)) return false;
	// The fields the Results tab shows; `model_digest`, `add_bos` and `sdpa_backend` came later
	// and may be missing.
	const strings = ['model', 'flock_commit', 'device', 'dtype', 'attention', 'created_at'];
	const versions = ['torch', 'transformers', 'tokenizers', 'datasets', 'python'];
	if (![...strings, ...versions].every((key) => typeof provenance[key] === 'string')) return false;
	if (typeof provenance.batch_tokens !== 'number' || typeof provenance.max_length !== 'number')
		return false;
	if (!Array.isArray(tasks) || !Array.isArray(suites)) return false;
	for (const t of tasks)
		if (
			!object(t) ||
			typeof t.task !== 'string' ||
			typeof t.task_hash !== 'string' ||
			typeof t.primary_metric !== 'string' ||
			typeof t.num_docs !== 'number' ||
			!object(t.metrics) ||
			// Scores are numbers, or null where eval wrote a non-finite one.
			!Object.values(t.metrics).every((v) => typeof v === 'number' || v === null) ||
			!object(t.dataset) ||
			typeof t.dataset.repo !== 'string' ||
			typeof t.dataset.revision !== 'string' ||
			typeof t.dataset.split !== 'string' ||
			!(typeof t.dataset.subset === 'string' || t.dataset.subset === null) ||
			// Schema 9 always writes the private mark (eval's reader refuses a file without it).
			(value.schema_version >= 9 && typeof t.dataset.private !== 'boolean') ||
			!object(t.truncation) ||
			!(Number.isInteger(t.truncation.docs) && (t.truncation.docs as number) >= 0)
		)
			return false;
	for (const s of suites)
		if (
			!object(s) ||
			typeof s.suite !== 'string' ||
			typeof s.suite_hash !== 'string' ||
			!Array.isArray(s.members) ||
			!s.members.every((m) => typeof m === 'string') ||
			!(typeof s.score === 'number' || s.score === null)
		)
			return false;
	// Rows are keyed by name.
	const names = (list: Record<string, unknown>[], key: string) => new Set(list.map((e) => e[key]));
	return (
		names(tasks, 'task').size === tasks.length && names(suites, 'suite').size === suites.length
	);
}

/**
 * An eval run's scores for the Evals tab (025 D183): each suite that has a score, then each
 * task's primary metric. A row is one name scored under one hash, so a task scored two ways
 * gets two rows rather than two numbers that only look comparable.
 */
export function evalScores(results: EvalResults): EvalScores {
	const rows: EvalRow[] = [];
	const values: Record<string, number | null> = {};
	for (const suite of results.suites) {
		if (suite.score === null) continue; // a suite that only groups others, or no finite mean
		const key = `suites/${suite.suite}@${suite.suite_hash}`;
		rows.push({
			key,
			kind: 'suite',
			name: suite.suite,
			metric: suite.metric,
			hash: suite.suite_hash
		});
		values[key] = suite.score;
	}
	for (const task of results.tasks) {
		const key = `${task.task}/${task.primary_metric}@${task.task_hash}`;
		const row = { key, kind: 'task' as const, name: task.task, metric: task.primary_metric };
		rows.push({ ...row, hash: task.task_hash });
		values[key] = task.metrics[task.primary_metric] ?? null;
	}
	return { rows, values };
}

/**
 * The Evals tab's rows over several runs: every row any run has, suites before tasks, each in
 * the order of the first run that has it. A name scored under two hashes keeps its rows
 * together, so the two are read one above the other.
 */
export function evalRows(runs: ModelEvalRun[]): EvalRow[] {
	const rows = new Map<string, EvalRow>();
	for (const run of runs)
		for (const row of run.scores?.rows ?? []) if (!rows.has(row.key)) rows.set(row.key, row);
	const byName = new Map<string, EvalRow[]>();
	for (const row of rows.values()) byName.set(row.name, [...(byName.get(row.name) ?? []), row]);
	const all = [...byName.values()].flat();
	return [...all.filter((r) => r.kind === 'suite'), ...all.filter((r) => r.kind === 'task')];
}

/**
 * Whether a metric is a share of docs right (`acc_raw`, `acc_per_char`, `accuracy`), shown as a
 * percent. A suite with no metric of its own averages its tasks' primary metrics, nearly always
 * accuracies: it reads as one when its score lies in [0, 1].
 */
export const isAccuracy = (metric: string | null, value: number) =>
	metric === null ? value >= 0 && value <= 1 : /^acc/.test(metric);

/**
 * A score as the eval pages show it: an accuracy as a percent to one decimal (`62.4%`), any other
 * metric (`bpb`, `perplexity`) to three decimals, so a column of them lines up. The exact value is
 * the hover hint.
 */
export function formatScore(value: number | null | undefined, metric: string | null): string {
	if (value == null || !Number.isFinite(value)) return '–';
	if (isAccuracy(metric, value)) return `${(100 * value).toFixed(1)}%`;
	return Math.abs(value) >= 1e4 ? formatNumber(value) : value.toFixed(3);
}

/** The results schema whose predictions first held text: an older run's items can't be read. */
export const ITEMS_SCHEMA = 11;

/** One run's items are read by these keeps, the first by default. */
export const runKeeps = (): { keep: ItemKeep; label: string }[] => [
	{ keep: 'wrong', label: t('evals.wrong') },
	{ keep: 'right', label: t('evals.right') },
	{ keep: 'all', label: t('evals.all') }
];

/**
 * An eval run's tasks with items to read, with how many docs each keep holds: those whose docs
 * are right or wrong (eval's `acc_*` metrics) and that have a score. Docs right are the
 * accuracy times the docs scored.
 */
export function itemTasks(results: EvalResults) {
	return results.tasks
		.filter((t) => t.primary_metric.startsWith('acc_') && t.metrics[t.primary_metric] != null)
		.map((t) => {
			const right = Math.round(t.metrics[t.primary_metric]! * t.num_docs);
			return { task: t.task, counts: { wrong: t.num_docs - right, right, all: t.num_docs } };
		});
}

const NOT_COMPARED = {
	only_a: 'compare.onlyAScored',
	only_b: 'compare.onlyBScored',
	task_hash: 'compare.otherTaskHash',
	not_accuracy: 'compare.notAccuracy',
	no_predictions: 'compare.noPredictions',
	no_outcome: 'compare.noOutcome'
} as const satisfies Record<string, MessageKey>;

/** Why eval's diff didn't compare a task, in words; a reason it doesn't know, as it came. */
export const notCompared = (reason: string) =>
	reason in NOT_COMPARED ? t(NOT_COMPARED[reason as keyof typeof NOT_COMPARED]) : reason;

/**
 * The compare page for run A, and B as `entity/project/id` when picked (E26: in the org's Evals,
 * `/evals/{org}/compare?a=project/run&b=project/run`). Without B, its picker opens.
 */
export function compareHref(entity: string, project: string, run: string, other = '') {
	const [, p, r] = other.split('/');
	return evalsCompareHref(entity, { project, run }, p && r ? { project: p, run: r } : null);
}

/** The items list's state as a link holds it (028), on the compare page and the Results tab. */
export function itemsViewOf(search: { get(key: string): string | null }): ItemsView {
	const page = Number(search.get('page'));
	return {
		// The list checks the task and keep against its own.
		task: search.get('task') ?? undefined,
		keep: (search.get('keep') as ItemKeep | null) ?? undefined,
		sort: search.get('sort') === 'doc' ? 'doc' : undefined,
		page: Number.isInteger(page) && page > 1 ? page : undefined,
		item: search.get('item') ?? undefined
	};
}

/** The current page with the items list's state in its search params, the rest kept. */
export const withItemsView = (url: { pathname: string; search: string }, view: ItemsView) =>
	withParams(url, {
		task: view.task,
		keep: view.keep,
		sort: view.sort,
		page: view.page?.toString(),
		item: view.item
	});

/** A margin as the items show it: its sign, then two decimals; a dash for none. */
export const signedMargin = (m: number | null) =>
	m === null ? '–' : `${m > 0 ? '+' : m < 0 ? '−' : ''}${Math.abs(m).toFixed(2)}`;

/** A question as the items show it: without the "Answer:" cue the prompt ends with. */
export const shownQuestion = (text: string) => text.replace(/\s*Answer:\s*$/, '');

/**
 * A doc id cut for its column: the part that truncates and the tail that always shows, so
 * `hellaswag-0123` reads `hella…-0123` when narrow.
 */
export function docIdParts(id: string): [string, string] {
	const cut = id.lastIndexOf('-');
	return cut > 0 ? [id.slice(0, cut), id.slice(cut)] : [id, ''];
}

/**
 * Why a run has no token texts, in the page's words: a failed fetch of the tokenizer (an HTTP
 * error from its hub) says only that its source is unavailable.
 */
export const tokenNote = (note: string) =>
	/https?:\/\/|huggingface|\b[45]\d\d\b/i.test(note) ? t('evals.sourceUnavailable') : note;

/**
 * Whether a key belongs to what it was typed in, not to a page's shortcuts: a field, a select or
 * list, a menu, a dialog or editable text.
 */
export const typedIn = (target: EventTarget | null) =>
	!!(target as Element | null)?.closest?.(
		'input, textarea, select, [role=combobox], [role=listbox], [role=menu], [role=dialog], [contenteditable=""], [contenteditable=true]'
	);
