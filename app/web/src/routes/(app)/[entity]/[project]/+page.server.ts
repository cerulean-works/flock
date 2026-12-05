import { workspacePreferences } from '#lib/server/snapshot.ts';
import { runActions } from '#lib/server/runs.ts';
import type { Actions, PageServerLoad } from './$types';

export const load: PageServerLoad = (event) => ({
	...workspacePreferences(event),
	viewer: event.locals.user?.id ?? 'public'
});
export const actions: Actions = runActions;
