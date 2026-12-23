import { error, redirect } from '@sveltejs/kit';
import { t } from '#lib/i18n/index.ts';
import { signIn } from '#lib/server/auth.ts';
import { takeCode, takeNext } from '#lib/server/session.ts';
import { PROVIDER_NAMES } from '#lib/types.ts';
import type { PageServerLoad } from './$types';

function back(message: string): never {
	redirect(303, `/login?${new URLSearchParams({ error: 'expired', message })}`);
}

// Where a sign-in with a provider lands: Flock hands over a one-time code, exchanged here for a
// session. Nothing renders; a failed exchange goes back to sign in.
export const load: PageServerLoad = async ({ cookies, params, url }) => {
	const code = url.searchParams.get('code') ?? '';
	if (!(params.provider in PROVIDER_NAMES)) error(404, t('settings.notFound'));
	if (!takeCode(cookies, code)) back(t('settings.codeExpired'));
	const path = `/api/v1/auth/${params.provider}/exchange`;
	const res = await signIn(cookies, path, { code }, takeNext(cookies));
	back(res.data.error);
};
