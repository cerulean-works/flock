import { error } from '@sveltejs/kit';
import { t } from '#lib/i18n/index.ts';
import { relayAnswer } from '#lib/server/datasets.ts';
import { projectPath } from '#lib/server/flock.ts';
import type { RequestHandler } from './$types';

/** A project's comments (`''`), a thread (`3`) or one of its comments (`3/14`), as Flock answers. */
const relay: RequestHandler = ({ params, request }) => {
	const { entity, project, op } = params;
	if (!/^(\d+(\/\d+)?)?$/.test(op)) error(404, t('settings.notFound'));
	return relayAnswer(`${projectPath(entity, project)}/comments${op && `/${op}`}`, request);
};

export const GET = relay;
export const POST = relay;
export const PATCH = relay;
export const DELETE = relay;
