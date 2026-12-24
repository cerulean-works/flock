import { error } from '@sveltejs/kit';
import { FLOCK_API_URL } from '$app/env/private';
import { t } from '#lib/i18n/index.ts';
import { keepCode, keepNext } from '#lib/server/session.ts';
import { call } from '#lib/server/telemetry.ts';
import { PROVIDER_NAMES } from '#lib/types.ts';
import type { RequestHandler } from './$types';

/**
 * Flock's sign-in with a provider (`start`, and the `callback` it returns to), on this site.
 * Browsers then needn't reach Flock, and the flow's cookie (scoped to this path) is set
 * on the dashboard's origin. Flock's redirects are passed back as they are, except that
 * a link to Flock's own address points here instead.
 */
export const GET: RequestHandler = async ({ params, url, request, cookies }) => {
	const { provider, step } = params;
	if (!(provider in PROVIDER_NAMES) || (step !== 'start' && step !== 'callback'))
		error(404, t('settings.notFound'));
	const query = new URLSearchParams(url.search);
	if (step === 'start') {
		keepNext(cookies, query.get('next'));
		query.delete('next');
	}
	const res = await call('flock-api', `${FLOCK_API_URL}/api/v1/auth/${provider}/${step}?${query}`, {
		headers: { cookie: request.headers.get('cookie') ?? '' },
		redirect: 'manual'
	}).catch(() => error(502, t('settings.notReachable')));
	const headers = new Headers({ 'cache-control': 'no-store' });
	const location = res.headers.get('location');
	if (location) headers.set('location', location.replace(FLOCK_API_URL, url.origin));
	const kept = res.headers.getSetCookie();
	for (const cookie of kept) headers.append('set-cookie', cookie);
	const code = step === 'callback' && location && new URL(location, url).searchParams.get('code');
	if (code && !kept.some((cookie) => cookie.startsWith('flock_code='))) keepCode(cookies, code);
	if (res.status >= 400) {
		const body = (await res.json().catch(() => null)) as { error?: string } | null;
		error(res.status as 404, body?.error ?? t('settings.providerFailed'));
	}
	return new Response(null, { status: res.status, headers });
};
