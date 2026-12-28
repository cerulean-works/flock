import { invalidate } from '$app/navigation';
import { t } from './i18n/index.ts';
import type { OrgImport as Job } from './types.ts';
import { formText } from './utils.ts';

/** What the org page's load depends on: polling invalidates it while an import runs. */
export const IMPORT = 'flock:org-import';

/** Re-run the page's load this often while an import runs and the tab is visible. */
export function pollImport(ms = 3_000) {
	const id = setInterval(() => {
		if (document.visibilityState === 'visible') invalidate(IMPORT);
	}, ms);
	return () => clearInterval(id);
}

/** What Flock takes to copy a W&B entity into an organization. */
export interface WandbImport {
	entity: string;
	api_key: string;
	base_url?: string;
}

/** The form fields of `WandbImportFields`. */
export const WANDB_FIELDS = {
	on: 'wandb',
	entity: 'wandb_entity',
	key: 'wandb_api_key',
	url: 'wandb_base_url'
} as const;

/**
 * The W&B import a form asks for: `null` when it doesn't, else the import or why it can't be
 * sent. The entity defaults to `entity` (the organization's own name), as wandb entities and
 * Flock organizations usually share it.
 */
export function wandbImport(
	form: FormData,
	entity = ''
): { value: WandbImport } | { error: string } | null {
	if (form.get(WANDB_FIELDS.on) !== 'on') return null;
	const chosen = formText(form, WANDB_FIELDS.entity) || entity;
	const api_key = formText(form, WANDB_FIELDS.key);
	const base_url = formText(form, WANDB_FIELDS.url);
	if (!chosen) return { error: t('settings.enterEntity') };
	if (!api_key) return { error: t('settings.enterWandbKey') };
	if (base_url && !/^https?:\/\/\S+$/.test(base_url)) return { error: t('settings.wandbUrl') };
	return { value: { entity: chosen, api_key, ...(base_url ? { base_url } : {}) } };
}

/** How long an import that stopped short stays on show, for someone to resume it. */
const ATTENTION = 3 * 86_400;

/**
 * Whether the import is worth showing: while it runs, or for a few days after it failed or was
 * interrupted. A finished or cancelled import leaves nothing behind.
 */
export function importShown(job: Job | null, now: number): job is Job {
	if (!job) return false;
	if (job.state === 'running') return true;
	if (job.state !== 'failed' && job.state !== 'interrupted') return false;
	return now - (job.finished_at ?? job.started_at) < ATTENTION;
}
