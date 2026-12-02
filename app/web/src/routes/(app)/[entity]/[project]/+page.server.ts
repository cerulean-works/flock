import { workspacePreferences } from '#lib/server/snapshot.ts';
import { runActions } from '#lib/server/runs.ts';
import type { Actions } from './$types';

export const load = workspacePreferences;
export const actions: Actions = runActions;
