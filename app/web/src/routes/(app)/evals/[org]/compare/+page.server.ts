import { error } from '@sveltejs/kit';
import { ITEMS_SCHEMA, RESULT_SCHEMAS, itemTasks } from '#lib/evals.ts';
import { pairCurveParams } from '#lib/data/run.ts';
import { t } from '#lib/i18n/index.ts';
import { snapshotBase64 } from '#lib/server/snapshot.ts';
import { readEvalResults } from '#lib/server/evals.ts';
import { flock, flockAnswer, projectPath } from '#lib/server/flock.ts';
import { accuracySuites, parseSide, type Side, type SideScores } from '#lib/leaderboard.ts';
import type { ItemDiff, RunDetail } from '#lib/types.ts';
import type { PageServerLoad } from './$types';

const runPath = (entity: string, project: string, run: string) =>
	`${projectPath(entity, project)}/runs/${encodeURIComponent(run)}`;

/**
 * A run's logged metrics' curves; a run whose curves can't be read charts nothing. Its system
 * metrics' are read in the browser once the System section is opened (D269).
 */
function curves(path: string, params: URLSearchParams) {
	return flock(`${path}/curves?${params}`)
		.then(snapshotBase64)
		.catch(() => null);
}

/**
 * A side's eval scores for the Scores tab (E23): an eval run's summary as `flock eval log` wrote
 * it, or a training run's in-loop evals at its step (its last when none is named), read as the
 * leaderboard reads them, with the steps it evaluated at.
 */
async function scoresOf(path: string, side: Side, run: RunDetail): Promise<SideScores> {
	const config = run.config ?? {};
	const validation = (config.validation ?? {}) as Record<string, unknown>;
	const members = (config.suite_members ?? validation.suite_members ?? {}) as Record<
		string,
		string[]
	>;
	const none: SideScores = { source: null, members, step: null, steps: [], values: {} };
	if ('task_hashes' in config) {
		const values: Record<string, number> = {};
		for (const [key, value] of Object.entries(run.summary ?? {}))
			if (key.includes('/') && !key.startsWith('_') && typeof value === 'number')
				values[key] = value;
		return Object.keys(values).length ? { ...none, source: 'eval', values } : none;
	}
	if (!run.history_keys.some((k) => k.startsWith('eval/'))) return none;
	const listed = await flockAnswer(`${path}/eval-steps`).catch(() => null);
	if (!listed?.ok) return none;
	const { steps } = (await listed.json()) as { steps: number[] };
	if (!steps.length) return none;
	const step = side.step != null && steps.includes(side.step) ? side.step : steps.at(-1)!;
	const at = await flockAnswer(`${path}/eval-steps?step=${step}`).catch(() => null);
	if (!at?.ok) return { ...none, source: 'training', steps, step };
	const { values } = (await at.json()) as { values: Record<string, number> };
	return { source: 'training', members, step, steps, values };
}

/**
 * Two runs of the org compared (E26: `/evals/{org}/compare?a=project/run&b=project/run`, a
 * training run's step after `@`). Every pair gets its charts, summary, config and system side by
 * side, and a pair with eval scores its Scores (E23); two eval runs also get eval's doc-by-doc
 * diff (025 D185), and an eval run beside a training run its own items. The diff and the curves
 * stream in after the page (031 D209). Without B the page asks for it; without A it lists the
 * viewer's recent pairs (E21).
 */
export const load: PageServerLoad = async ({ params, url, isDataRequest, request }) => {
	const org = params.org;
	const sideA = parseSide(url.searchParams.get('a'));
	const sideB = parseSide(url.searchParams.get('b'));
	// In English, as Flock's own 404s: the error page reads what's missing from it.
	if (url.searchParams.get('a') && !sideA) error(404, 'run not found');
	if (url.searchParams.get('b') && !sideB) error(404, 'run not found');
	const empty = { org, b: null, compared: null, single: null, curves: null, scores: null };
	if (!sideA) return { ...empty, a: null, sideA: null, sideB: null };
	const pathA = runPath(org, sideA.project, sideA.run);
	const read = (path: string) => flock(path).then((res) => res.json() as Promise<RunDetail>);
	if (!sideB) return { ...empty, a: await read(pathA), sideA, sideB: null };

	const pathB = runPath(org, sideB.project, sideB.run);
	// Both runs first, so one the viewer can't read is the usual 404 (or sign-in), as on its page.
	const [a, b] = await Promise.all([read(pathA), read(pathB)]);
	const query = pairCurveParams(a, b);
	const pairCurves = isDataRequest
		? null
		: Promise.all([curves(pathA, query), curves(pathB, query)]);

	// One eval run beside a training run (or any run with no items): only its side has items.
	const evalSides = (['a', 'b'] as const).filter((s) => (s === 'a' ? a : b).job_type === 'eval');
	const lone = evalSides.length === 1 ? evalSides[0] : null;
	// A few small requests: the page waits for them, so a pair opens on the right view.
	const [scoresA, scoresB, results] = await Promise.all([
		scoresOf(pathA, sideA, a),
		scoresOf(pathB, sideB, b),
		lone && readEvalResults(lone === 'a' ? pathA : pathB)
	]);
	const scores =
		scoresA.source && scoresB.source
			? { a: scoresA, b: scoresB, percent: accuracySuites(scoresA, scoresB) }
			: null;
	const pair = { org, a, b, sideA, sideB, curves: pairCurves, scores };
	if (lone) {
		// Its items, as its own page lists them; none from a file without text, or of a schema
		// the dashboard doesn't read (only its number is checked).
		const version = results?.schema_version ?? 0;
		const readable = results && RESULT_SCHEMAS.includes(version) && version >= ITEMS_SCHEMA;
		const tasks = readable ? itemTasks(results) : [];
		// Whether the other side logged in-loop evals, for the line that names it.
		const trained = (lone === 'a' ? scoresB : scoresA).source === 'training';
		const single = tasks.length ? { side: lone, tasks, trained } : null;
		return { ...pair, compared: null, single };
	}
	// Neither is an eval run: no items either side.
	if (a.job_type !== 'eval') return { ...pair, compared: null, single: null };
	// The diff comes after the page, streamed: on two whole-bank runs it reads hundreds of MB of
	// predictions for seconds, and a linked task's items need only the task's name to start.
	const other = `${org}/${sideB.project}/${sideB.run}`;
	// Flock drops one still waiting for its turn once the browser has left.
	const compared = flockAnswer(`${pathA}/diff?with=${encodeURIComponent(other)}`, {
		signal: request.signal
	}).then(async (res) => {
		if (res.ok) return { diff: (await res.json()) as ItemDiff, refusal: null };
		const body = (await res.json().catch(() => null)) as { error?: string } | null;
		// With both runs readable, a 404 means a run has no results file.
		if (res.status !== 404 && res.status !== 409)
			error(res.status as 500, body?.error ?? t('evals.flockResponded', { status: res.status }));
		return {
			diff: null,
			refusal: body?.error ?? t('evals.flockResponded', { status: res.status })
		};
	});
	// SvelteKit catches a streamed promise only once it renders. A diff failing before then would
	// be an unhandled rejection, which ends the server; the page still reads the failure.
	compared.catch(() => {});
	return { ...pair, compared, single: null };
};
