import { toast } from '@cerulean-works/ui';
import { SvelteMap } from 'svelte/reactivity';
import { invalidateAll } from '$app/navigation';
import { t } from '#lib/i18n/index.ts';
import type { Pin } from '#lib/leaderboard.ts';

/**
 * The org leaderboard's pins as run menus read them (E25): Add to leaderboard, or Remove from
 * leaderboard for a run already on it. One list per org, read on first use and kept up to date by
 * this browser's own changes.
 */
class Pins {
	/** `org` → its pins as `project/run` keys; absent until read. */
	readonly #byOrg = new SvelteMap<string, Set<string>>();
	readonly #reading = new Map<string, Promise<void>>();

	/** Read the org's pins (once; again with `fresh`). */
	load(org: string, fresh = false): Promise<void> {
		if (!fresh && this.#reading.has(org)) return this.#reading.get(org)!;
		const reading = fetch(`/api/orgs/${encodeURIComponent(org)}/leaderboard/runs`)
			.then((res) => (res.ok ? (res.json() as Promise<{ runs: Pin[] }>) : { runs: [] }))
			.then(({ runs }) => {
				this.#byOrg.set(org, new Set(runs.map((p) => `${p.project}/${p.run}`)));
			})
			.catch(() => {});
		this.#reading.set(org, reading);
		return reading;
	}

	/** Whether the run is pinned; null until the org's pins are read. */
	has(org: string, project: string, run: string): boolean | null {
		const pins = this.#byOrg.get(org);
		if (!pins) {
			void this.load(org);
			return null;
		}
		return pins.has(`${project}/${run}`);
	}

	/**
	 * Pin or unpin runs, or with `board` add them to or take them off that named board (041),
	 * then refresh the page's data (the leaderboard redraws). `names` say what the toast names.
	 * Flock refuses a run with no eval scores: its reason is shown.
	 */
	async set(
		org: string,
		runs: { project: string; run: string; name: string }[],
		pinned: boolean,
		board: string | null = null
	) {
		const failed: string[] = [];
		const done: string[] = [];
		await Promise.all(
			runs.map(async ({ project, run, name }) => {
				const res = await fetch(
					`/api/orgs/${encodeURIComponent(org)}/leaderboard/runs/${encodeURIComponent(project)}/${encodeURIComponent(run)}${board ? `?board=${encodeURIComponent(board)}` : ''}`,
					{ method: pinned ? 'PUT' : 'DELETE' }
				).catch(() => null);
				if (!res?.ok) {
					const body = (await res?.json().catch(() => null)) as { error?: string } | null;
					failed.push(
						res?.status === 409
							? t('leaderboard.noEvalScores', { name })
							: (body?.error ?? t('leaderboard.pinFailed', { name }))
					);
					return;
				}
				done.push(name);
				// A run's menu reads the org's own pins only.
				if (board) return;
				const pins = this.#byOrg.get(org) ?? new Set<string>();
				// eslint-disable-next-line svelte/prefer-svelte-reactivity -- replaced whole, never mutated
				const next = new Set(pins);
				if (pinned) next.add(`${project}/${run}`);
				else next.delete(`${project}/${run}`);
				this.#byOrg.set(org, next);
			})
		);
		if (failed.length) toast.error(failed.join('\n'));
		if (done.length) {
			const told = { n: done.length, name: done[0], board };
			toast.success(pinned ? t('leaderboard.added', told) : t('leaderboard.removed', told));
		}
		await invalidateAll();
	}
}

export const pins = new Pins();
