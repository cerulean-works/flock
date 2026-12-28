import { deserialize } from '$app/forms';
import { t } from '#lib/i18n/index.ts';
import { goto, invalidateAll } from '$app/navigation';

/**
 * Posts one of a page's form actions without a form, for a ConfirmDialog's `onconfirm`: it
 * resolves with the action's data once the change has landed and the page's data is read again
 * (or its redirect followed), and rejects with the action's refusal, which the dialog shows.
 */
export async function postAction(
	action: string,
	fields: Record<string, string | number>
): Promise<Record<string, unknown>> {
	const body = new FormData();
	for (const [name, value] of Object.entries(fields)) body.set(name, String(value));
	const response = await fetch(action, {
		method: 'POST',
		body,
		headers: { 'x-sveltekit-action': 'true' }
	});
	const result = deserialize(await response.text());
	if (result.type === 'failure')
		throw new Error(String(result.data?.error ?? t('common.somethingWrong')));
	if (result.type === 'error') throw new Error(result.error?.message ?? t('common.somethingWrong'));
	if (result.type === 'redirect') {
		// eslint-disable-next-line svelte/no-navigation-without-resolve -- the action's own redirect
		await goto(result.location, { invalidateAll: true });
		return {};
	}
	await invalidateAll();
	return result.data ?? {};
}
