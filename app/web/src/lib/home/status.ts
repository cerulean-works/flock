import type { HomeRun } from '#lib/home/runs.ts';
import { t } from '#lib/i18n/index.ts';
import { relativeTime } from '#lib/utils.ts';
import { runHref } from '#lib/workspace/url.ts';

/** The one line on the command field's top edge (H3): a fact, an action, and how to forget it. */
export interface Status {
	/** Stable for the fact, so a dismissal holds until something new happens. */
	id: string;
	tone: 'failed' | 'done';
	text: string;
	action: { label: string; href: string };
}

/**
 * The most pressing thing since the viewer last looked, by fixed rank: one of their runs failed
 * or crashed, or one of their runs finished. Null when there's nothing worth the space. The
 * budget's state is the Budget tile's to show (amber from 80%, red over), not a second line here.
 */
export function homeStatus(
	mine: HomeRun[],
	since: number,
	now: number,
	dismissed: ReadonlySet<string>
): Status | null {
	const out: Status[] = [];
	for (const r of mine)
		if ((r.kind === 'run_failed' || r.kind === 'run_crashed') && r.at > since) {
			out.push({
				id: `failed:${r.project}/${r.id}`,
				tone: 'failed',
				text: t(r.state === 'crashed' ? 'home.runCrashed' : 'home.runFailed', {
					name: r.name,
					when: relativeTime(r.at, now)
				}),
				action: { label: t('home.logs'), href: `${runHref(r.org, r.project, r.id)}?tab=logs` }
			});
			break;
		}
	for (const r of mine)
		if (r.kind === 'run_finished' && r.at > since) {
			out.push({
				id: `finished:${r.project}/${r.id}`,
				tone: 'done',
				text: t('home.runFinished', { name: r.name, when: relativeTime(r.at, now) }),
				action: { label: t('common.open'), href: runHref(r.org, r.project, r.id) }
			});
			break;
		}
	return out.find((s) => !dismissed.has(s.id)) ?? null;
}
