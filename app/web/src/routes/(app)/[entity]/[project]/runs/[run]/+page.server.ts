import { isHttpError } from '@sveltejs/kit';
import { creditsConfigured } from '#lib/server/credits.ts';
import { CREDITS } from '#lib/utils.ts';
import { readEvalResults } from '#lib/server/evals.ts';
import { projectPath, flock } from '#lib/server/flock.ts';
import { runActions } from '#lib/server/runs.ts';
import { RUN_POINTS } from '#lib/data/run.ts';
import type { Billing, RunDetail, RunHistory, RunModels } from '#lib/types.ts';
import type { Actions, PageServerLoad } from './$types';

/** Something the page can go without: missing (or not allowed) becomes null. */
const optional = <T>(promise: Promise<T>) =>
	promise.catch((err: unknown) => {
		if (isHttpError(err) && err.status < 500) return null;
		throw err;
	});

/**
 * A run with its logged metrics' curves, whoever logged it and the org's currency. The curves
 * are read before the run itself: live updates resume from the run's line counts, so points
 * logged in between are streamed again rather than missed twice over. Its system metrics are
 * named by the run; their curves are read in the browser once the System section is opened
 * (D269), after the run, so the same holds for them.
 *
 * Outside the org there's no price (the run's cost is null, D113) and no checkpoints to list:
 * neither is asked for.
 */
export const load: PageServerLoad = async ({ params, parent }) => {
	const path = `${projectPath(params.entity, params.project)}/runs/${encodeURIComponent(params.run)}`;
	const member = parent().then(({ shell }) => shell.access !== 'public');
	const [history, billing, models] = await Promise.all([
		flock(`${path}/history?stream=history&max_points=${RUN_POINTS}`).then(
			(res) => res.json() as Promise<RunHistory>
		),
		member.then((yes) =>
			yes
				? optional(
						flock(`/api/v1/orgs/${encodeURIComponent(params.entity)}/billing`).then(
							(res) => res.json() as Promise<Billing>
						)
					)
				: null
		),
		// The model versions it made and those it scored (D108, 025 D183), for the Overview.
		member.then((yes) =>
			yes ? optional(flock(`${path}/models`).then((res) => res.json() as Promise<RunModels>)) : null
		)
	]);
	const run = (await (await flock(path)).json()) as RunDetail;
	// A run's results file, for its Results tab (025 D184): any run that has one, whatever its
	// job type says.
	const results = await readEvalResults(path);
	const owner = run.owner_user ?? null;
	return {
		run,
		history,
		owner: owner && { id: owner.id, name: owner.name, avatar_url: owner.avatar_url },
		currency: billing ? (creditsConfigured() ? CREDITS : billing.currency) : null,
		models,
		results,
		/** Relative times are from the server's clock, so SSR and hydration agree. */
		now: Date.now() / 1000
	};
};

/** Editing, moving and deleting the run, as from the project's runs table. */
export const actions: Actions = runActions;
