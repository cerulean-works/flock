import { isHttpError } from '@sveltejs/kit';
import { creditsConfigured } from '#lib/server/credits.ts';
import { CREDITS } from '#lib/utils.ts';
import { readEvalResults } from '#lib/server/evals.ts';
import { projectPath, flock } from '#lib/server/flock.ts';
import { runActions } from '#lib/server/runs.ts';
import { snapshotBase64 } from '#lib/server/snapshot.ts';
import { openingCurveQuery } from '#lib/data/run-navigation.ts';
import type { Billing, RunDetail, RunModels } from '#lib/types.ts';
import type { Actions, PageServerLoad } from './$types';

/** Something the page can go without: missing (or not allowed) becomes null. */
const optional = <T>(promise: Promise<T>) =>
	promise.catch((err: unknown) => {
		if (isHttpError(err) && err.status < 500) return null;
		throw err;
	});

/** The curve snapshot carries its own live cursor, so the run detail can load alongside it.
 * Embed the curves for SSR. Client navigations read the binary relay directly.
 */
export const load: PageServerLoad = async ({ params, parent, isDataRequest }) => {
	const path = `${projectPath(params.entity, params.project)}/runs/${encodeURIComponent(params.run)}`;
	const member = parent().then(({ shell }) => shell.access !== 'public');
	const [run, inlineCurves, billing, models] = await Promise.all([
		flock(path).then((res) => res.json() as Promise<RunDetail>),
		isDataRequest
			? undefined
			: flock(`${path}/curves?${openingCurveQuery}`).then((res) =>
					res.status === 204 ? null : snapshotBase64(res)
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
	// A run's results file, for its Results tab (025 D184): any run that has one, whatever its
	// job type says.
	const results = await readEvalResults(path);
	const owner = run.owner_user ?? null;
	return {
		run,
		inlineCurves,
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
