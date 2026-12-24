import {
	FLOCK_CANOPY_ACCESS_ID,
	FLOCK_CANOPY_ACCESS_SECRET,
	FLOCK_CANOPY_PUBLIC_URL,
	FLOCK_CANOPY_URL
} from '$app/env/private';

import { call } from './telemetry.ts';

/**
 * Whether Flock is told where Canopy is: Home then shows its cluster glance, and its NCHC wallet
 * stands in for Flock's GPU budget.
 */
export const canopyConfigured = () => !!FLOCK_CANOPY_URL;

/** Canopy as people open it, for Home's links (`/slurm`, `/burn`). */
export const canopyPage = (path: string) => `${FLOCK_CANOPY_PUBLIC_URL ?? FLOCK_CANOPY_URL}${path}`;

/**
 * GETs a path of Canopy's read-only API as this server reaches it, with the Access service token
 * when one is set. A redirect is an error, so the token never leaves Canopy's origin. Only called
 * once `canopyConfigured()`.
 */
export function canopyGet(path: string, timeoutMs: number, headers: Record<string, string> = {}) {
	const access: Record<string, string> =
		FLOCK_CANOPY_ACCESS_ID && FLOCK_CANOPY_ACCESS_SECRET
			? {
					'CF-Access-Client-Id': FLOCK_CANOPY_ACCESS_ID,
					'CF-Access-Client-Secret': FLOCK_CANOPY_ACCESS_SECRET
				}
			: {};
	return call('canopy', `${FLOCK_CANOPY_URL}${path}`, {
		headers: { ...headers, ...access },
		redirect: 'error',
		signal: AbortSignal.timeout(timeoutMs)
	});
}
