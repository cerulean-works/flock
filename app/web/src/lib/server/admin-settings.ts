import { fail, redirect } from '@sveltejs/kit';
import { t } from '#lib/i18n/index.ts';
import { refreshUser } from '#lib/server/auth.ts';
import { change, refused, flock } from '#lib/server/flock.ts';
import type { OrgInfo, UserInfo } from '#lib/types.ts';
import { formText, orgDisplayNameError, orgIdError } from '#lib/utils.ts';
import { wandbImport } from '#lib/wandb.ts';
import { orgHref } from '#lib/workspace/url.ts';
import type { Actions } from '@sveltejs/kit';

/** Super admin settings (`/admin/…`): every organization and account. */

// Flock refuses everyone but super admins (403), which the error page shows.
export async function loadAdmin() {
	const [users, orgs] = await Promise.all([
		flock('/api/v1/users').then((r) => r.json() as Promise<{ users: UserInfo[] }>),
		// Every organization, for a super admin.
		flock('/api/v1/orgs').then((r) => r.json() as Promise<{ orgs: OrgInfo[] }>)
	]);
	return { users: users.users, orgs: orgs.orgs, now: Date.now() / 1000 };
}

function userId(form: FormData) {
	const id = Number(form.get('user'));
	return Number.isInteger(id) ? id : null;
}

export const adminActions: Actions = {
	/**
	 * A new organization, with its creator as its first admin: on to inviting people, and to the
	 * progress of its W&B import if it has one.
	 */
	createOrg: async ({ request }) => {
		const form = await request.formData();
		const displayName = formText(form, 'display_name');
		const name = formText(form, 'id');
		const invalid = orgDisplayNameError(displayName) ?? orgIdError(name);
		if (invalid) return fail(400, { error: invalid });
		const wandb = wandbImport(form, name);
		if (wandb && 'error' in wandb) return fail(400, { error: wandb.error });
		const res = await change<OrgInfo>('POST', '/api/v1/orgs', {
			name,
			display_name: displayName,
			...(wandb ? { wandb: wandb.value } : {})
		});
		if (refused(res)) return res;
		await refreshUser();
		redirect(303, orgHref(name, 'members'));
	},

	superadmin: async ({ locals, request }) => {
		const form = await request.formData();
		const user = userId(form);
		if (user === null) return fail(400, { error: t('settings.noSuchUser') });
		const is_superadmin = form.get('value') === 'true';
		const res = await change<UserInfo>('PATCH', `/api/v1/users/${user}`, { is_superadmin });
		if (refused(res)) return res;
		if (user === locals.user?.id) {
			await refreshUser();
			// Giving it up leaves nothing here for you.
			if (!is_superadmin) redirect(303, '/account');
		}
		return { user: res.data };
	},

	reset: async ({ request }) => {
		const user = userId(await request.formData());
		if (user === null) return fail(400, { error: t('settings.noSuchUser') });
		const res = await change<{ url: string; expires_at: number }>(
			'POST',
			`/api/v1/users/${user}/password-reset`
		);
		if (refused(res)) return res;
		return { reset: res.data };
	},

	deleteUser: async ({ request }) => {
		const user = userId(await request.formData());
		if (user === null) return fail(400, { error: t('settings.noSuchUser') });
		const res = await change('DELETE', `/api/v1/users/${user}`);
		if (refused(res)) return res;
		return { deleted: user };
	}
};
