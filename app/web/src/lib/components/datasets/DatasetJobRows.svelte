<script lang="ts">
	import { Button, toast } from '@cerulean-works/ui';
	import { t } from '#lib/i18n/index.ts';
	import { jobText, jobsAt } from '#lib/forks.ts';
	import type { DatasetJobList } from '#lib/forks.svelte.ts';
	import type { Scope } from '#lib/scope.ts';
	import type { DatasetJob } from '#lib/types.ts';

	// Blends and datasets being made independent in this folder (D176), as rows above the
	// listing, as Hugging Face imports show.
	interface Props {
		scope: Scope;
		list: DatasetJobList;
		folder: string;
	}

	let { scope, list, folder }: Props = $props();

	const rows = $derived(jobsAt(list.shown, scope, folder));
	let cancelling = $state<number | null>(null);

	async function cancel(job: DatasetJob) {
		cancelling = job.id;
		try {
			await list.cancel(job.id);
		} catch (e) {
			toast.error((e as Error).message);
		} finally {
			cancelling = null;
		}
	}
</script>

{#if rows.length}
	<!-- One muted line a job, over the folder's table: no fill, a × to hide it; one that went well is a toast instead. -->
	<ul class="mb-3 grid gap-0.5" aria-label={t('datasets.jobs')}>
		{#each rows as job (job.id)}
			<li class="group/job flex min-h-7 items-center gap-3 text-body text-muted-foreground">
				<p class="min-w-0 truncate tabular-nums">
					{jobText(job)}
				</p>
				{#if job.state === 'running'}
					<div
						class="h-1 w-24 flex-none overflow-hidden rounded-full bg-muted"
						role="progressbar"
						aria-label={t('datasets.jobProgress', { dest: job.dest })}
						aria-valuemin={0}
						aria-valuemax={100}
						aria-valuenow={Math.round(job.progress * 100)}
					>
						<div
							class="h-full rounded-full bg-primary transition-[width]"
							style:width="{Math.max(2, job.progress * 100)}%"
						></div>
					</div>
					{#if job.kind === 'blend'}
						<Button
							variant="quiet"
							size="bar"
							onclick={() => cancel(job)}
							pending={cancelling === job.id}
						>
							{t('common.cancel')}
						</Button>
					{/if}
				{:else}
					{#if job.error}<span class="min-w-0 truncate text-destructive">{job.error}</span>{/if}
					<Button
						variant="quiet"
						size="icon-bar"
						class="size-6"
						aria-label={t('common.hide')}
						onclick={() => list.hide(job.id)}
						icon="x"
					/>
				{/if}
			</li>
		{/each}
	</ul>
{/if}
